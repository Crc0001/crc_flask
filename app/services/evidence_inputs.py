import re


MAX_MALDI_TXT_BYTES = 2 * 1024 * 1024
MAX_MALDI_TXT_LABEL = f"{MAX_MALDI_TXT_BYTES // (1024 * 1024)} MB"
MAX_16S_QUERY_LENGTH = 2000
_SEQUENCE_PATTERN = re.compile(r"[ACGTURYSWKMBDHVN.\-]+", re.IGNORECASE | re.ASCII)


def normalize_16s_sequence(raw):
    """Read one plain-text or FASTA sequence without its FASTA title."""
    if not isinstance(raw, str):
        raise ValueError("16S RNA 序列必须是文本")

    lines = raw.strip().lstrip("\ufeff").strip().splitlines()
    if lines and lines[0].startswith(">"):
        if not lines[0][1:].strip():
            raise ValueError("FASTA 标题不能为空")
        lines = lines[1:]
    if any(line.lstrip().startswith(">") for line in lines):
        raise ValueError("每次仅支持提交一条 FASTA 记录")

    sequence = "".join("".join(lines).split())
    if not sequence:
        raise ValueError("请输入 16S RNA 序列")
    if len(sequence) < 50:
        raise ValueError("序列长度过短（至少需要50个碱基）")
    if len(sequence) > MAX_16S_QUERY_LENGTH:
        raise ValueError(f"序列过长（上限 {MAX_16S_QUERY_LENGTH} 个碱基）")
    if not _SEQUENCE_PATTERN.fullmatch(sequence):
        raise ValueError("16S RNA 序列包含无效字符，请检查后重新提交")
    return sequence.upper()
