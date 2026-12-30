"""Chroma 集合常量（统一集合命名）。

- meeting_segments: 会议转录句 / 对话窗口块 / 纪要字段（doc_type ∈ sentence/turn_block/minutes_field）
- kb_chunks:        知识库文件父子块（chunk_type ∈ parent/child）
"""

MEETING_SEGMENTS_COLLECTION = "meeting_segments"
KB_CHUNKS_COLLECTION = "kb_chunks"

# 会议集合内的文档类型
DOC_TYPE_SENTENCE = "sentence"
DOC_TYPE_TURN_BLOCK = "turn_block"
DOC_TYPE_MINUTES_FIELD = "minutes_field"
ALL_DOC_TYPES = (DOC_TYPE_MINUTES_FIELD, DOC_TYPE_TURN_BLOCK, DOC_TYPE_SENTENCE)

# 知识库集合内的块类型
CHUNK_TYPE_PARENT = "parent"
CHUNK_TYPE_CHILD = "child"
