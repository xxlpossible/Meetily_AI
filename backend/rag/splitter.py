"""
文本分块器
==========

提供四种分块策略，分别适配不同场景：

1. split_documents（通用递归分块）
    使用 RecursiveCharacterTextSplitter，按标点符号递归切分。
    适用于纯文本场景（如会议转录结果），不感知 Markdown 结构。

2. split_markdown_documents（Markdown 结构化分块）
    使用 LangChain 的 MarkdownTextSplitter，按 Markdown 标题 / 段落 /
    列表等结构边界切分。保留给旧调用方（task/tasks.py parse_knowledge_file）。

3. split_markdown_structure（结构感知 + small-to-big 父子块）
    按 Markdown 标题层级切分章节并记录 heading_path；表格（连续 `|` 行）与
    代码块（``` 围栏）不切断；无标题纯文本退化为递归分块。
    父块 = 章节（~1200–1500 字符），子块 = ~300–400 字符（overlap ~50）用于 embedding。
    —— 新知识库索引服务 services/kb_indexing_service.py 使用。

4. split_summary_documents（摘要级分块）
    对 AI 已提炼的结构化内容（摘要、行动项），直接包装为 Document
    不做拆分，保留完整语义。

设计原则：
    - 分块参数集中为类常量，便于统一调优
    - Markdown 分块优先保证结构完整，通用分块优先保证长度均匀
"""

import re
from dataclasses import dataclass, field

from langchain_core.documents import Document
from langchain_text_splitters import (
    MarkdownTextSplitter,
    RecursiveCharacterTextSplitter,
)
from loguru import logger

# Markdown 标题行：# ~ ###### + 空格 + 标题文本（可选尾部 #）
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


@dataclass
class ChildChunk:
    """子块（用于 embedding 检索）。"""
    text: str
    heading_path: str
    chunk_index: int = 0
    page: int | None = None


@dataclass
class ParentChunk:
    """父块（章节级上下文，命中子块后回填给 LLM）。"""
    text: str
    heading_path: str
    parent_index: int = 0
    children: list[ChildChunk] = field(default_factory=list)
    page: int | None = None


class Splitter:
    """文本分块器：通用递归分块 + Markdown 结构化分块 + small-to-big 父子块。"""

    # —— 分块参数（可根据嵌入模型上下文窗口统一调优）——
    CHUNK_SIZE: int = 400
    CHUNK_OVERLAP: int = 150

    # —— small-to-big 参数 ——
    PARENT_CHUNK_SIZE: int = 1400      # 父块（章节）目标上限字符数（~1200–1500）
    CHILD_CHUNK_SIZE: int = 400        # 子块目标上限字符数（~300–400）
    CHILD_CHUNK_OVERLAP: int = 50      # 子块间重叠字符数

    # 通用递归分块的分隔符（优先级从高到低）
    _SEPARATORS = ["\n\n", "\n", "。", "！", "？", ".", "!", "?", ",", "，"]

    @classmethod
    def split_documents(cls, documents: list[Document]) -> list[Document]:
        """
        通用递归分块（适用于纯文本，如转录结果）。

        使用 RecursiveCharacterTextSplitter 按标点符号递归切分，
        不感知 Markdown 结构，长度均匀但可能在语义边界中间断开。

        :param documents: LangChain Document 列表
        :return: 分块后的 Document 列表
        """
        text_splitter = RecursiveCharacterTextSplitter(
            separators=cls._SEPARATORS,
            chunk_size=cls.CHUNK_SIZE,
            chunk_overlap=cls.CHUNK_OVERLAP,
            length_function=len,
        )
        chunks = text_splitter.split_documents(documents)
        return chunks

    @classmethod
    def split_markdown_documents(cls, documents: list[Document]) -> list[Document]:
        """
        Markdown 结构化分块（适用于 MarkItDown 转换后的 MD 文档）。

        使用 LangChain 的 MarkdownTextSplitter，按 Markdown 标题（#）、
        段落、列表、代码块等结构边界切分，避免破坏标题层级与表格完整性，
        对知识库检索的召回质量有明显提升。

        :param documents: LangChain Document 列表（page_content 为 Markdown）
        :return: 分块后的 Document 列表（保留原 metadata）
        """
        markdown_splitter = MarkdownTextSplitter(
            chunk_size=cls.CHUNK_SIZE,
            chunk_overlap=cls.CHUNK_OVERLAP,
        )
        chunks = markdown_splitter.split_documents(documents)
        logger.info(f"[Splitter] Markdown 分块完成: {len(documents)} 篇 -> {len(chunks)} 块")
        return chunks

    @classmethod
    def split_summary_documents(cls, documents: list[Document]) -> list[Document]:
        """
        摘要级分块（不拆分，仅包装为 Document）。

        适用于 AI 已提炼的结构化内容（会议摘要、行动项、主题分段），
        这些内容天然具有高信息密度和全局视角，拆分反而破坏完整性。

        调用方负责：
        - 将 summary / action 作为单篇 Document 传入
        - 将 theme_segmentation 按【主题名称】边界拆分后再传入

        :param documents: LangChain Document 列表（篇幅适中，不需要拆分）
        :return: 直接返回输入（不拆分），仅包装确保 metadata 不丢失
        """
        result: list[Document] = []
        for doc in documents:
            content = doc.page_content.strip()
            if content:
                result.append(Document(
                    page_content=content,
                    metadata=dict(doc.metadata) if doc.metadata else {}
                ))
        logger.info(f"[Splitter] 摘要级分块: {len(documents)} 篇 -> {len(result)} 篇（不拆分）")
        return result

    # ------------------------------------------------------------------ #
    # 结构感知 + small-to-big 父子块
    # ------------------------------------------------------------------ #
    @classmethod
    def split_markdown_structure(cls, documents: list[Document]) -> list[ParentChunk]:
        """
        结构感知分块 + small-to-big 父子块。

        - 按 Markdown 标题层级（#/##/###…）切分章节，记录 heading_path（"第1章 > 1.2 安装"）
        - 表格（连续 `|` 行）与代码块（``` / ~~~ 围栏）不切断；超长时整块保留为单一 chunk
        - 无标题纯文本退化为递归分块（heading_path 为空字符串）
        - 父块 = 章节（~1200–1500 字符，超长章节再拆父块）；子块 = ~300–400 字符（含 overlap ~50）

        :param documents: LangChain Document 列表（page_content 为 Markdown/纯文本）
        :return: ParentChunk 列表（每个父块携带其 children 子块）
        """
        parents: list[ParentChunk] = []
        for doc in documents:
            text = doc.page_content or ""
            if not text.strip():
                continue
            metadata = doc.metadata or {}
            page = metadata.get("page")
            if not isinstance(page, int):
                page = None
            sections = cls._parse_markdown_sections(text)
            for heading_path, body in sections:
                if not body.strip():
                    # 仅标题无正文的章节不产出块（如父标题行本身）
                    continue
                section_text = cls._compose_section_text(heading_path, body)
                if not section_text.strip():
                    continue
                parent_texts = cls._sticky_heading(
                    cls._split_preserving_blocks(section_text, cls.PARENT_CHUNK_SIZE, overlap=0),
                    heading_path,
                )
                for parent_text in parent_texts:
                    parent = ParentChunk(
                        text=parent_text,
                        heading_path=heading_path,
                        parent_index=len(parents),
                        page=page,
                    )
                    child_texts = cls._sticky_heading(
                        cls._split_preserving_blocks(
                            parent_text, cls.CHILD_CHUNK_SIZE, overlap=cls.CHILD_CHUNK_OVERLAP
                        ),
                        heading_path,
                    )
                    for child_index, child_text in enumerate(child_texts):
                        parent.children.append(ChildChunk(
                            text=child_text,
                            heading_path=heading_path,
                            chunk_index=child_index,
                            page=page,
                        ))
                    if not parent.children:
                        continue
                    parents.append(parent)

        total_children = sum(len(p.children) for p in parents)
        logger.info(
            f"[Splitter] 结构感知分块完成: {len(documents)} 篇 -> "
            f"{len(parents)} 父块 / {total_children} 子块"
        )
        return parents

    # ---- 内部辅助 ---- #
    @classmethod
    def _parse_markdown_sections(cls, text: str) -> list[tuple[str, str]]:
        """按 Markdown 标题层级切章节，返回 [(heading_path, body)]；代码围栏内的 # 不算标题。"""
        sections: list[tuple[str, str]] = []
        stack: list[tuple[int, str]] = []
        current_path = ""
        buf: list[str] = []
        in_code = False
        fence = "```"

        def flush() -> None:
            sections.append((current_path, "\n".join(buf)))

        for line in text.splitlines():
            stripped = line.strip()
            if in_code:
                buf.append(line)
                if stripped.startswith(fence) and stripped.strip(fence[0]) == "":
                    in_code = False
                continue
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_code = True
                fence = stripped[:3]
                buf.append(line)
                continue
            match = _HEADING_RE.match(line)
            if match:
                flush()
                level = len(match.group(1))
                title = match.group(2).strip()
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
                current_path = " > ".join(t for _, t in stack)
                buf = []
                continue
            buf.append(line)

        flush()
        return sections

    @staticmethod
    def _sticky_heading(chunks: list[str], heading_path: str) -> list[str]:
        """若首块仅为标题路径行（如紧随其后的是超长表格/代码块），把它并入下一块，避免产生只有标题的碎块。"""
        if not heading_path or len(chunks) < 2:
            return chunks
        if chunks[0].strip() == heading_path.strip():
            merged = f"{chunks[0].strip()}\n{chunks[1].lstrip()}"
            return [merged] + chunks[2:]
        return chunks

    @staticmethod
    def _compose_section_text(heading_path: str, body: str) -> str:
        body = (body or "").strip()
        if not body:
            return ""
        if heading_path:
            return f"{heading_path}\n{body}".strip()
        return body

    @classmethod
    def _tokenize_units(cls, text: str) -> list[tuple[str, str]]:
        """把文本切成有序单元：("protected", 表格/代码块) | ("plain", 普通文本)。"""
        lines = text.splitlines()
        units: list[tuple[str, str]] = []
        plain_buf: list[str] = []
        i = 0
        n = len(lines)

        def flush_plain() -> None:
            if plain_buf:
                units.append(("plain", "\n".join(plain_buf)))
                plain_buf.clear()

        while i < n:
            stripped = lines[i].strip()
            # 代码块围栏（``` 或 ~~~）：整块保护
            if stripped.startswith("```") or stripped.startswith("~~~"):
                flush_plain()
                fence = stripped[:3]
                block = [lines[i]]
                i += 1
                while i < n:
                    block.append(lines[i])
                    cur = lines[i].strip()
                    if cur.startswith(fence) and cur.strip(fence[0]) == "":
                        i += 1
                        break
                    i += 1
                units.append(("protected", "\n".join(block)))
                continue
            # 表格：连续 `|` 开头的行整块保护
            if stripped.startswith("|"):
                flush_plain()
                block = []
                while i < n and lines[i].strip().startswith("|"):
                    block.append(lines[i])
                    i += 1
                units.append(("protected", "\n".join(block)))
                continue
            plain_buf.append(lines[i])
            i += 1

        flush_plain()
        return units

    @classmethod
    def _split_plain(cls, text: str, size: int) -> list[str]:
        if len(text.strip()) <= size:
            return [text.strip()]
        splitter = RecursiveCharacterTextSplitter(
            separators=cls._SEPARATORS,
            chunk_size=max(1, size),
            chunk_overlap=0,
            length_function=len,
        )
        return splitter.split_text(text)

    @staticmethod
    def _overlap_tail(prev: str, overlap: int) -> str:
        """取上一块尾部 overlap 字符作为下一块前缀；尾部含代码围栏/表格时放弃重叠。"""
        if overlap <= 0 or not prev:
            return ""
        tail = prev[-overlap:]
        if "```" in tail or "~~~" in tail:
            return ""
        if any(line.lstrip().startswith("|") for line in tail.splitlines()):
            return ""
        for sep in ("\n", "。", "！", "？", ". ", "；", " "):
            idx = tail.find(sep)
            if idx != -1 and idx + len(sep) < len(tail):
                tail = tail[idx + len(sep):]
                break
        return tail.strip()

    @classmethod
    def _split_preserving_blocks(cls, text: str, max_size: int, overlap: int = 0) -> list[str]:
        """在保护表格/代码块不被切断的前提下，按 max_size 打包成块；相邻块可带 overlap 重叠。"""
        units = cls._tokenize_units(text)
        chunks: list[str] = []
        current = ""
        piece_limit = max(1, max_size - overlap) if overlap > 0 else max_size

        def flush() -> None:
            nonlocal current
            if current.strip():
                chunks.append(current.strip())
            current = ""

        for kind, unit in units:
            unit = unit.strip("\n")
            if not unit.strip():
                continue
            if kind == "protected":
                if len(unit.strip()) > max_size:
                    # 超长保护块：整块保留为单一 chunk
                    prev = current
                    flush()
                    chunks.append(unit.strip())
                    continue
                if current and len(current) + 1 + len(unit) > max_size:
                    prev = current
                    flush()
                    tail = cls._overlap_tail(prev, overlap)
                    current = f"{tail}\n{unit}" if tail else unit
                    if len(current) > max_size:
                        current = unit
                else:
                    current = f"{current}\n{unit}" if current else unit
                continue

            # 普通文本：按 piece_limit 递归切分后再打包
            for piece in cls._split_plain(unit, piece_limit):
                piece = piece.strip()
                if not piece:
                    continue
                if current and len(current) + 1 + len(piece) > max_size:
                    prev = current
                    flush()
                    tail = cls._overlap_tail(prev, overlap)
                    current = f"{tail}\n{piece}" if tail else piece
                    if len(current) > max_size:
                        current = piece
                else:
                    current = f"{current}\n{piece}" if current else piece

        flush()
        return chunks
