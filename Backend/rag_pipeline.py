from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain_community.embeddings import HuggingFaceEmbeddings


_EMBEDDINGS = None


def _get_embeddings():
    global _EMBEDDINGS
    if _EMBEDDINGS is None:
        _EMBEDDINGS = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-MiniLM-L6-v2"
        )
    return _EMBEDDINGS


def create_vector_store(text: str):
    """Convert raw text into a FAISS vector store."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=700,
        chunk_overlap=120,
    )
    docs = splitter.split_text(text)

    # Guard against huge uploads making embedding time explode.
    if len(docs) > 1200:
        docs = docs[:1200]

    embeddings = _get_embeddings()
    return FAISS.from_texts(docs, embeddings)
