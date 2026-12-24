# -*- coding: utf-8 -*-
"""按「标准号 + 章节」切片，每片 300~500 字，段首强制元信息头。

切片规则（对应规划 5.3）：
- 每段正文 250~440 字，加上元信息头后整片不超过 500 字（用户要求不要长段落）。
- 以条款号（``3`` / ``3.2`` / ``4.2.1.5`` / ``附录 A`` / ``表 1``）作为边界。
- 超长条款按 ``。；`` 再切，续段沿用同一章节号并标注「（续）」。
- 段首元信息头：
      【标准：GB/T 4458.4-2003 机械制图 尺寸注法】【章节：3.2 线性尺寸的注法】【页码：5】
"""

from __future__ import annotations

import re
import unicodedata

# 部分国标 PDF 的文字层把拉丁字母映射到了 0x72xx 的汉字码位（字体子集 bug）。
_PSEUDO_LATIN = {
    "犃": "A", "犅": "B", "犆": "C", "犌": "G", "犚": "R", "犜": "T",
    "犪": "a", "犫": "b", "犮": "c", "犱": "d", "犲": "e", "犳": "f", "犵": "g",
    "犺": "h", "犻": "i", "犽": "k", "犾": "l", "犿": "m", "狀": "n", "狅": "o",
    "狆": "p", "狉": "r", "狊": "s", "狋": "t", "狌": "u", "狑": "w", "狓": "x",
}
_PAGE = re.compile(r"^\[第\s*(\d+)\s*页\]$", re.M)
_CLAUSE = re.compile(
    r"^(?P<num>(?:\d{1,2}(?:\.\d{1,2}){0,4})|附录\s*[A-ZＡ-Ｚ]|表\s*\d+)\s*[、.．]?\s*(?P<title>.*)$")


def _is_clause_line(line: str):
    """排除封面日期、标准号续行等假条款号。"""
    # OCR 常把 “3.1” 读成 “3. 1”，先压掉小数点两侧空格
    line = re.sub(r"(?<=\d)\s*[.．]\s*(?=\d)", ".", line)
    m = _CLAUSE.match(line)
    if not m:
        return None
    title = m.group("title").strip()
    if not title:                                # 纯数字行（多为表格数值）
        return None
    if title[:1].isdigit():                      # 2009 01 01 实施
        return None
    if title.startswith(("—", "–", "-", "／", "/")):  # 1—2008 / 10609.1
        return None
    if not re.match(r"[一-鿿]", title):          # 20 ° R15 / M20-68
        return None
    if any(k in line for k in ("实施", "发布", "代替")) and len(line) < 30:
        return None
    return m

BODY_MIN, BODY_MAX, CHUNK_MAX = 250, 440, 500


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    for src, dst in _PSEUDO_LATIN.items():
        text = text.replace(src, dst)
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def _pages(text: str):
    parts = _PAGE.split(text)
    # parts = ['', '1', page1, '2', page2, ...]
    for i in range(1, len(parts) - 1, 2):
        yield int(parts[i]), parts[i + 1].strip()


def _split_sentences(block: str, limit: int):
    """把超长段落按句号切到 limit 以内。"""
    pieces, buf = [], ""
    for sent in re.split(r"(?<=[。；！？])", block):
        if not sent:
            continue
        if buf and len(buf) + len(sent) > limit:
            pieces.append(buf)
            buf = sent
        else:
            buf += sent
    if buf:
        pieces.append(buf)
    # 单句仍超长：按行/字符硬切，保证不越上限
    out = []
    for p in pieces:
        while len(p) > limit:
            cut = p.rfind("\n", 0, limit)
            cut = cut if cut > limit * 0.5 else limit
            out.append(p[:cut])
            p = p[cut:]
        if p:
            out.append(p)
    return out


def _header(std_no: str, std_name: str, clause: str, page: int) -> str:
    return f"【标准：{std_no} {std_name}】【章节：{clause}】【页码：{page}】"


def chunk_document(text: str, std_no: str, std_name: str) -> list[dict]:
    """把一篇标准切成带元信息头的片段。"""
    text = normalize_text(text)
    sections: list[tuple[str, int, list[str]]] = []
    clause, page_no, buf = "正文", 1, []

    def flush():
        nonlocal buf
        body = "\n".join(buf).strip()
        if body:
            sections.append((clause, page_no, [body]))
        buf = []

    for page_no, page_text in _pages(text):
        for line in page_text.splitlines():
            s = line.strip()
            if not s:
                continue
            if re.fullmatch(r"前\s*言|目\s*次|引\s*言", s):
                flush()
                clause = s.replace(" ", "")
                buf.append(s)
                continue
            m = _is_clause_line(s)
            # 每个编号条款都作为边界（短条款由 _merge_short 合并回 300 字左右），
            # 避免大段正文被挂到错误的章节号下。
            if m:
                flush()
                clause = m.group("num").strip()
                title = m.group("title").strip()
                # 带句号的“标题”其实是正文条款，章节号只留编号
                if title and not title.endswith(("。", "；", "，", ":")) and len(title) <= 20:
                    clause += " " + title
            buf.append(s)
    flush()

    chunks = []
    for clause_text, start_page, blocks in sections:
        body = "\n".join(blocks)
        hdr = _header(std_no, std_name, clause_text, start_page)
        budget = CHUNK_MAX - len(hdr) - 4  # 预留“（续）”/章节区间增长
        if len(body) <= budget:
            pieces = [body]
        else:
            pieces = _split_sentences(body, budget)
        for idx, piece in enumerate(pieces):
            piece = piece.strip()
            if len(piece) < 20 and idx == len(pieces) - 1 and chunks:
                # 极短尾巴并入上一片
                prev = chunks[-1]
                if len(prev["text"]) + len(piece) + 1 <= CHUNK_MAX + 40:
                    prev["text"] += "\n" + piece
                    continue
            head = _header(std_no, std_name, clause_text + ("（续）" if idx else ""), start_page)
            chunks.append({
                "text": head + "\n" + piece,
                "standard": std_no,
                "name": std_name,
                "clause": clause_text,
                "clause_start": clause_text,
                "clause_end": clause_text,
                "page": start_page,
            })
    return _merge_short(chunks, std_no, std_name)


def _merge_short(chunks: list[dict], std_no: str, std_name: str) -> list[dict]:
    """把过短的相邻片合并到 300 字左右，避免上下文里全是碎条款。

    合并只发生在同一标准内；合并后沿用第一片的章节号（正文里仍能读到后续条款）。
    """
    merged: list[dict] = []
    for c in chunks:
        if merged:
            prev = merged[-1]
            prev_body = prev["text"].split("\n", 1)[-1]
            cur_body = c["text"].split("\n", 1)[-1]
            if (len(prev_body) < 300 or len(cur_body) < 180) and \
                    len(prev["text"]) + len(cur_body) + 1 <= CHUNK_MAX:
                prev["clause_end"] = c.get("clause_end", c["clause"])
                start, end = prev["clause_start"], prev["clause_end"]
                prev["clause"] = start if start == end else f"{start}～{end}"
                prev["text"] = (_header(std_no, std_name, prev["clause"], prev["page"])
                                + "\n" + prev_body + "\n" + cur_body)
                continue
        merged.append(c)
    # 丢掉合并后仍是碎片的（图注、坐标数字等），它们只会污染检索
    return [c for c in merged if len(c["text"].split("\n", 1)[-1]) >= 40]
