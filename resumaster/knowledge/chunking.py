"""文档加载（含路径沙盒）与切块。

支持格式：
- 文本类：.md / .markdown / .txt / .text
- PDF：.pdf（通过 pypdf 按页提取，并生成「## 第 N 页」标题）
- Word：.docx（通过 python-docx 按真实阅读顺序提取标题、正文段落与表格）
- 表格类：.csv / .tsv / .xlsx（按工作表分节，每行拼成「列名：值」自包含记录，跨切块不丢表头）

切块策略是「结构优先 + 自然边界多级回退」：
1. 先按 Markdown 标题切成章节（自动忽略代码块 ``` / ~~~ 里的 # 注释），
   并把上级标题拼成面包屑（如「项目经历 > 智能体项目」），让每个切块自带上下文；
2. 章节正文超过阈值时，按 空行（段落）→ 单换行（列表项/表格行）→ 句末标点 → 字符窗口
   逐级切分，尽量不在词或日期中间拦腰截断；
3. 相邻切块之间优先按完整句子/短行保留重叠（overlap），且严格控制不超过 chunk_size。
"""

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path
from statistics import median
from typing import Any

from resumaster.config import get_settings

# 切块大小按「字符数」而不是 token：中文场景下字符数更直观，也不依赖额外分词库
MAX_CHUNK_CHARS = 500
CHUNK_OVERLAP_CHARS = 80

_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
_PDF_SUFFIXES = {".pdf"}
_DOCX_SUFFIXES = {".docx"}
_CSV_SUFFIXES = {".csv", ".tsv"}
_XLSX_SUFFIXES = {".xlsx"}
SUPPORTED_SUFFIXES = (
    _TEXT_SUFFIXES | _PDF_SUFFIXES | _DOCX_SUFFIXES | _CSV_SUFFIXES | _XLSX_SUFFIXES
)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?;])\s*")
_DOCX_HEADING_STYLE_RE = re.compile(r"^(?:heading|标题)\s*(\d+)$", re.IGNORECASE)
_TRAILING_PUNCT = set("：:。；;，,！？!?、")


def sandbox_root() -> Path:
    """知识库允许读取文件的根目录（data/），防止 Agent 被诱导去读电脑上其它敏感文件。"""
    root = get_settings().data_dir
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def knowledge_dir() -> Path:
    """推荐放简历/面经/JD 的目录：data/knowledge/。"""
    path = sandbox_root() / "knowledge"
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_source_path(source: str) -> Path:
    """把用户/模型给的来源解析成沙盒内的真实文件路径。

    支持四种常见写法：
    - 已有笔记标题：「AI Agent 核心概念速记」 -> data/notes/AI Agent 核心概念速记.md
    - 相对 data/ 目录的路径：「knowledge/简历.docx」或「notes/xxx.md」
    - 相对项目根目录的路径：「data/knowledge/简历.docx」或「data\\notes\\xxx.md」（与 list_knowledge_docs 输出一致）
    - 沙盒内的绝对路径
    """
    cleaned = source.strip().strip('"').strip("'")
    if not cleaned:
        raise ValueError("source 不能为空")

    root = sandbox_root()
    project_root = root.parent
    candidate = Path(cleaned)

    def _in_sandbox(path: Path) -> bool:
        return path == root or root in path.parents

    if candidate.is_absolute():
        resolved = candidate.resolve()
        if not _in_sandbox(resolved):
            raise ValueError(f"出于安全限制，只能导入 {root} 目录内的文件（收到：{source}）")
    else:
        direct = (root / candidate).resolve()
        if not _in_sandbox(direct):
            raise ValueError(f"出于安全限制，只能导入 {root} 目录内的文件（收到：{source}）")

        search_candidates = [
            direct,
            (project_root / candidate).resolve(),
            (root / "notes" / f"{cleaned}.md").resolve(),
            (root / "knowledge" / cleaned).resolve(),
            (root / "knowledge" / f"{cleaned}.md").resolve(),
        ]
        resolved = direct
        for option in search_candidates:
            if _in_sandbox(option) and option.exists() and option.is_file():
                resolved = option
                break

    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"没有找到文件：{source}（请确认它放在 data/knowledge/ 或 data/notes/ 下）")
    return resolved


def relative_source_path(path: Path) -> str:
    """把绝对路径转成相对项目根目录的展示用路径（引用溯源时显示）。"""
    base = get_settings().data_dir.parent.resolve()
    try:
        return str(path.resolve().relative_to(base))
    except ValueError:
        return str(path)


def load_document_text(path: Path) -> str:
    """读取并标准化文档正文为 Markdown 文本，供后续统一按章节切块。"""
    suffix = path.suffix.lower()
    if suffix in _TEXT_SUFFIXES:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix in _PDF_SUFFIXES:
        return _extract_pdf_text(path)
    if suffix in _DOCX_SUFFIXES:
        return _extract_docx_text(path)
    if suffix in _CSV_SUFFIXES:
        return _extract_csv_text(path)
    if suffix in _XLSX_SUFFIXES:
        return _extract_xlsx_text(path)
    if suffix in {".doc", ".xls"}:
        modern = ".docx" if suffix == ".doc" else ".xlsx"
        raise ValueError(f"暂不支持旧版二进制格式 {suffix}，请先在 Office/WPS 中另存为 {modern} 后再导入")
    supported = "、".join(sorted(SUPPORTED_SUFFIXES))
    raise ValueError(f"暂不支持的文件类型 {suffix}（目前支持：{supported}）")


def _extract_pdf_text(path: Path) -> str:
    """提取 PDF 文字，并把每页包成一个二级标题，让引用能精确到页码。"""
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise RuntimeError(
            "解析 PDF 需要依赖 pypdf。请先执行 `uv add pypdf`，"
            "或把 PDF 内容另存为 Markdown/TXT 后再导入。"
        ) from error

    try:
        reader = PdfReader(str(path))
        pages: list[str] = []
        for page_no, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"## 第 {page_no} 页\n\n{text}")
    except Exception as error:
        raise ValueError(f"解析 PDF 失败（文件可能已损坏或受密码保护）：{error}") from error

    if not pages:
        raise ValueError("这份 PDF 没有提取出任何文字（可能是扫描图片版 PDF，需要先做 OCR）")
    return "\n\n".join(pages)


def _format_table_rows(rows: list[list[str]]) -> str:
    """把二维表格渲染成「每行自包含列名」的文本。

    为什么不直接输出普通 Markdown 表格？
    因为超长表格被切成多块时，第 2 块之后会丢失第 1 行的表头，模型就看不懂每列是什么意思；
    改成「- 列名1：值1 | 列名2：值2」后，每一行都自带完整字段语境，检索和重排都更准。
    """
    cleaned_rows = [[cell.strip() for cell in row] for row in rows if any(cell.strip() for cell in row)]
    if not cleaned_rows:
        return ""
    if len(cleaned_rows) == 1:
        return " | ".join(cell for cell in cleaned_rows[0] if cell)

    raw_headers = cleaned_rows[0]
    headers = [header or f"列{index + 1}" for index, header in enumerate(raw_headers)]
    lines = [f"字段：{' | '.join(headers)}"]

    for row in cleaned_rows[1:]:
        pairs: list[str] = []
        for index, value in enumerate(row):
            if not value:
                continue
            label = headers[index] if index < len(headers) else f"列{index + 1}"
            pairs.append(f"{label}：{value}")
        if pairs:
            lines.append("- " + " | ".join(pairs))

    return "\n".join(lines)


def _docx_body_font_size(doc: Any) -> float | None:
    """估算 Word 文档正文的常规字号（取各段字号中位数），用于识别未套用 Heading 样式的加粗小标题。"""
    sizes: list[float] = []
    for para in doc.paragraphs:
        if not para.text.strip():
            continue
        for run in para.runs:
            if run.text.strip() and run.font.size is not None:
                sizes.append(float(run.font.size.pt))
    return median(sizes) if sizes else None


def _docx_heading_level(para: Any, body_pt: float | None) -> int | None:
    """判断一个 Word 段落是否为标题，返回 1~6 级；普通正文返回 None。"""
    style_name = (para.style.name or "").strip() if para.style is not None else ""
    if style_name.lower() in {"title", "标题"}:
        return 1
    match = _DOCX_HEADING_STYLE_RE.match(style_name)
    if match is not None:
        return max(1, min(6, int(match.group(1))))

    # 很多中文 Word 简历不用内置 Heading 样式，而是「短行 + 全行加粗 + 字号大于正文」
    text = para.text.strip()
    if not text or len(text) > 24 or "\n" in text or "\t" in text or text[-1] in _TRAILING_PUNCT:
        return None
    non_empty_runs = [run for run in para.runs if run.text.strip()]
    if not non_empty_runs:
        return None
    all_bold = all(bool(run.bold) for run in non_empty_runs)
    run_sizes = [float(run.font.size.pt) for run in non_empty_runs if run.font.size is not None]
    if all_bold and body_pt is not None and run_sizes and max(run_sizes) >= body_pt + 1.0:
        return 2
    return None


def _extract_docx_table(table: Any) -> str:
    """提取 Word 表格（按横向合并单元格去重）：单格信息卡片保留换行，多行表格按行列规整。"""
    rows: list[list[str]] = []
    for row in table.rows:
        seen_tc: set[int] = set()
        cells: list[str] = []
        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in seen_tc:
                continue
            seen_tc.add(tc_id)
            cell_lines = [line.strip() for line in cell.text.splitlines() if line.strip()]
            cells.append("\n".join(cell_lines))
        if any(cells):
            rows.append(cells)

    if not rows:
        return ""
    # 简历顶部个人信息卡片通常是 1 行 1~2 格，直接保留内部换行最自然
    if len(rows) == 1:
        return "\n".join(cell for cell in rows[0] if cell)

    # 多行表格把单元格内部换行压成「 / 」，再交给表格规整器
    compact_rows = [[cell.replace("\n", " / ") for cell in row] for row in rows]
    return _format_table_rows(compact_rows)


def _extract_docx_text(path: Path) -> str:
    """按文档真实阅读顺序提取 Word 段落、标题与表格。"""
    try:
        from docx import Document
        from docx.table import Table
    except ImportError as error:
        raise RuntimeError("解析 Word(.docx) 需要依赖 python-docx，请先执行 `uv add python-docx`。") from error

    try:
        doc = Document(str(path))
        body_pt = _docx_body_font_size(doc)
        blocks: list[str] = []
        for item in doc.iter_inner_content():
            if isinstance(item, Table):
                table_text = _extract_docx_table(item)
                if table_text:
                    blocks.append(table_text)
                continue

            text = re.sub(r"[ \t]+", " ", item.text).strip()
            if not text:
                continue
            level = _docx_heading_level(item, body_pt)
            if level is not None:
                blocks.append(f"{'#' * level} {text}")
            else:
                blocks.append(text)
    except Exception as error:
        raise ValueError(f"解析 Word(.docx) 失败（文件可能已损坏或受密码保护）：{error}") from error

    if not blocks:
        raise ValueError("这份 Word 文档没有提取出任何文字内容")
    return "\n\n".join(blocks)


def _decode_csv_bytes(raw: bytes) -> str:
    """兼容 UTF-8（含 BOM）与中文 Windows Excel 默认的 GB18030 编码。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_csv_text(path: Path) -> str:
    """提取 CSV / TSV 表格数据，每行转为带列名的自包含记录。"""
    try:
        text = _decode_csv_bytes(path.read_bytes())
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except Exception as error:
        raise ValueError(f"解析 {path.suffix} 文件失败：{error}") from error

    rendered = _format_table_rows(rows)
    if not rendered:
        raise ValueError(f"这份 {path.suffix} 文件没有任何有效数据")
    return rendered


def _stringify_excel_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def _extract_xlsx_text(path: Path) -> str:
    """提取 Excel(.xlsx) 全部非空工作表，按工作表名生成二级标题方便引用溯源。"""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise RuntimeError("解析 Excel(.xlsx) 需要依赖 openpyxl，请先执行 `uv add openpyxl`。") from error

    workbook = None
    try:
        workbook = load_workbook(str(path), read_only=True, data_only=True)
        sheets: list[str] = []
        for sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
            rows = [
                [_stringify_excel_cell(cell) for cell in row]
                for row in worksheet.iter_rows(values_only=True)
            ]
            rendered = _format_table_rows(rows)
            if rendered:
                sheets.append(f"## {sheet_name}\n\n{rendered}")
    except Exception as error:
        raise ValueError(f"解析 Excel(.xlsx) 失败（文件可能已损坏或受密码保护）：{error}") from error
    finally:
        if workbook is not None:
            workbook.close()

    if not sheets:
        raise ValueError("这份 Excel 文件没有任何有效文字内容")
    return "\n\n".join(sheets)


def _split_sections(text: str) -> list[tuple[str, str]]:
    """按 Markdown 标题切成 (面包屑标题, 正文) 列表，自动忽略代码块里的 # 注释。"""
    sections: list[tuple[str, str]] = []
    heading_stack: list[tuple[int, str]] = []
    current_heading = ""
    buffer: list[str] = []
    fence_char = ""
    fence_len = 0

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append((current_heading, body))
        buffer.clear()

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        fence_match = _FENCE_RE.match(line)
        if fence_char:
            buffer.append(line)
            if (
                fence_match is not None
                and fence_match.group(1)[0] == fence_char
                and len(fence_match.group(1)) >= fence_len
                and not fence_match.group(2).strip()
            ):
                fence_char = ""
                fence_len = 0
            continue

        if fence_match is not None:
            marker = fence_match.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            buffer.append(line)
            continue

        match = _HEADING_RE.match(line)
        if match is None:
            buffer.append(line)
            continue

        flush()
        level = len(match.group(1))
        title = match.group(2).strip()
        while heading_stack and heading_stack[-1][0] >= level:
            heading_stack.pop()
        heading_stack.append((level, title))
        current_heading = " > ".join(item[1] for item in heading_stack)

    flush()
    return sections


def _split_oversized(text: str, chunk_size: int, overlap: int) -> list[str]:
    """兜底：把实在找不到自然边界的超长片段按字符窗口硬切。"""
    safe_overlap = min(max(0, overlap), max(0, chunk_size - 1))
    step = max(1, chunk_size - safe_overlap)
    return [
        text[start : start + chunk_size].strip()
        for start in range(0, len(text), step)
        if text[start : start + chunk_size].strip()
    ]


def _split_long_line(line: str, chunk_size: int, overlap: int) -> list[str]:
    """把单行超长文本优先按中英文句末标点切分，仍超长时再字符硬切。"""
    if len(line) <= chunk_size:
        return [line]

    sentences = [item.strip() for item in _SENTENCE_SPLIT_RE.split(line) if item.strip()]
    if len(sentences) <= 1:
        return _split_oversized(line, chunk_size, overlap)

    atomic: list[str] = []
    for sentence in sentences:
        if len(sentence) <= chunk_size:
            atomic.append(sentence)
        else:
            atomic.extend(_split_oversized(sentence, chunk_size, overlap))
    return _pack_units(atomic, sep="", chunk_size=chunk_size, overlap=overlap)


def _select_overlap_units(
    units: list[str],
    *,
    sep: str,
    max_overlap_chars: int,
) -> list[str]:
    """从上一块末尾挑出若干完整单元作为重叠前缀，避免在词语或日期中间截断。"""
    if max_overlap_chars <= 0 or not units:
        return []

    picked: list[str] = []
    used = 0
    for unit in reversed(units):
        extra = len(unit) + (len(sep) if picked else 0)
        if used + extra > max_overlap_chars:
            break
        picked.append(unit)
        used += extra
    picked.reverse()
    return picked


def _pack_units(units: list[str], *, sep: str, chunk_size: int, overlap: int) -> list[str]:
    """把已保证 <= chunk_size 的原子单元贪心拼块，每块严格 <= chunk_size。"""
    chunks: list[str] = []
    current_units: list[str] = []
    current_len = 0

    for unit in units:
        extra = len(unit) + (len(sep) if current_units else 0)
        if not current_units:
            current_units = [unit]
            current_len = len(unit)
            continue

        if current_len + extra <= chunk_size:
            current_units.append(unit)
            current_len += extra
            continue

        chunks.append(sep.join(current_units))
        # 重叠上限既不超过 overlap，也保证拼上新单元后严格 <= chunk_size
        budget = min(overlap, chunk_size - len(unit) - len(sep))
        overlap_units = _select_overlap_units(current_units, sep=sep, max_overlap_chars=budget)
        current_units = [*overlap_units, unit]
        current_len = len(sep.join(current_units))

    if current_units:
        chunks.append(sep.join(current_units))
    return chunks


def _split_long_text(body: str, chunk_size: int, overlap: int) -> list[str]:
    """多级自然边界切分：空行（段落）→ 单换行（列表/表格行）→ 句子 → 字符硬切。"""
    cleaned = body.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    paragraphs = [para.strip() for para in re.split(r"\n\s*\n", cleaned) if para.strip()]
    units: list[str] = []
    for para in paragraphs:
        if len(para) <= chunk_size:
            units.append(para)
            continue

        # 超长段落（常见于无空行的 Markdown 列表或表格）先按单换行拆行，尽量保留每行完整
        lines = [line.rstrip() for line in para.split("\n") if line.strip()]
        if len(lines) > 1:
            line_units: list[str] = []
            for line in lines:
                line_units.extend(_split_long_line(line, chunk_size, overlap))
            units.extend(_pack_units(line_units, sep="\n", chunk_size=chunk_size, overlap=overlap))
        else:
            units.extend(_split_long_line(para, chunk_size, overlap))

    return _pack_units(units, sep="\n\n", chunk_size=chunk_size, overlap=overlap)


def split_document(
    text: str,
    *,
    chunk_size: int = MAX_CHUNK_CHARS,
    overlap: int = CHUNK_OVERLAP_CHARS,
) -> list[tuple[str, str]]:
    """把整篇文档切成 [(面包屑标题, 切块正文)] 列表。"""
    drafts: list[tuple[str, str]] = []
    for heading, body in _split_sections(text):
        for piece in _split_long_text(body, chunk_size, overlap):
            cleaned = piece.strip()
            if cleaned:
                drafts.append((heading, cleaned))
    return drafts
