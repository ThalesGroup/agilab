"""PDF retrieval and Ollama adapters for the optional local assistant.

The adapters match AGILAB's existing seven-part retrieval contract. Dependencies
are imported only when a user requests retrieval, keeping bare installs small.
The local vector index stores document metadata as JSON rather than pickle.
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

CUSTOM_PROMPT_TEMPLATE = (
    "Answer the question using the following document excerpts. "
    "If the excerpts do not contain the answer, say so.\n\n"
    "{context}\n\nQuestion: {question}\nAnswer:"
)


class RetrievalChain:
    def __init__(self, llm: Any, db: Any, prompt: str) -> None:
        self.llm, self.db, self.prompt = llm, db, prompt

    def invoke(self, request: str | dict[str, Any]) -> dict[str, Any]:
        question = request if isinstance(request, str) else str(request.get("query", ""))
        documents = self.db.similarity_search(question, k=4)
        context = "\n\n".join(document.page_content for document in documents)
        response = self.llm.invoke(self.prompt.format(context=context, question=question))
        answer = response.content if hasattr(response, "content") else response
        return {"result": str(answer), "source_documents": documents}


def load_adapters(*, import_module: Callable[[str], Any] = importlib.import_module) -> tuple[Any, ...]:
    """Load the explicitly declared retrieval libraries, with actionable errors."""
    try:
        import numpy as np

        Document = import_module("langchain_core.documents").Document
        splitter_class = import_module("langchain_text_splitters").RecursiveCharacterTextSplitter
        embeddings_class = import_module("langchain_huggingface").HuggingFaceEmbeddings
        ollama_class = import_module("langchain_ollama").OllamaLLM
        faiss = import_module("faiss")
        reader_class = import_module("pypdf").PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "Install the local assistant dependencies with `uv pip install \"agilab[local-llm]\"` "
            f"to enable PDF retrieval ({exc})."
        ) from exc

    def create_chunks(documents: list[Any]) -> list[Any]:
        return splitter_class(chunk_size=1000, chunk_overlap=200).split_documents(documents)

    def load_embedding_model() -> Any:
        return embeddings_class(
            model_name=os.getenv("UOAIC_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
            model_kwargs={"device": os.getenv("UOAIC_EMBEDDING_DEVICE", "cpu")},
        )

    def load_pdf_files(directory: str) -> list[Any]:
        documents = []
        for path in sorted(Path(directory).rglob("*")):
            if not path.is_file() or path.suffix.lower() != ".pdf":
                continue
            for page_number, page in enumerate(reader_class(str(path)).pages):
                text = page.extract_text() or ""
                if text.strip():
                    documents.append(Document(page_content=text, metadata={"source": str(path), "page": page_number}))
        return documents

    model_configuration = {}

    def configure_model(configuration: dict[str, str]) -> None:
        model_configuration.update(configuration)

    def configured(name: str, default: str) -> str:
        return str(model_configuration.get(name) or os.getenv(name, default))

    def load_llm() -> Any:
        endpoint = configured("UOAIC_OLLAMA_ENDPOINT", os.getenv("OLLAMA_HOST", "http://localhost:11434"))
        return ollama_class(
            model=configured("UOAIC_MODEL", "mistral"),
            base_url=endpoint.rstrip("/"),
            temperature=float(configured("UOAIC_TEMPERATURE", "0.1")),
        )

    class VectorIndex:
        """Search a native FAISS L2 index in document insertion order."""

        def __init__(self, index: Any, documents: list[Any], embeddings: Any) -> None:
            self.index = index
            self.documents = documents
            self.embedding_function = embeddings

        def similarity_search(self, query: str, k: int = 4) -> list[Any]:
            if k <= 0 or not self.documents:
                return []
            vector = np.asarray([self.embedding_function.embed_query(query)], dtype=np.float32)
            if vector.shape != (1, self.index.d):
                raise ValueError("Embedding dimensions changed. Rebuild the local assistant index.")
            _, indices = self.index.search(vector, min(k, len(self.documents)))
            return [self.documents[i] for i in indices[0] if i >= 0]

    def build_vector_db(documents: list[Any], embeddings: Any, directory: str) -> VectorIndex:
        if not documents:
            raise ValueError("No documents to index.")
        vectors = np.asarray(
            embeddings.embed_documents([doc.page_content for doc in documents]), dtype=np.float32
        )
        if vectors.ndim != 2 or vectors.shape[0] != len(documents) or not vectors.shape[1]:
            raise ValueError("Expected one non-empty embedding vector per document.")
        index = faiss.IndexFlatL2(vectors.shape[1])
        index.add(vectors)
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        records = {
            str(i): {"id": f"doc-{i}", "content": doc.page_content, "metadata": doc.metadata}
            for i, doc in enumerate(documents)
        }
        faiss.write_index(index, str(target / "index.faiss"))
        (target / "documents.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        return VectorIndex(index, documents, embeddings)

    def load_vector_db(directory: str, embeddings: Any) -> Any:
        target = Path(directory)
        try:
            records = json.loads((target / "documents.json").read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValueError("Rebuild the local assistant index to create its JSON document store.") from exc
        if not isinstance(records, dict):
            raise ValueError("Invalid local assistant document store")
        mapping, documents = {}, {}
        for raw_index, record in records.items():
            index = int(raw_index)
            if index < 0 or not isinstance(record, dict):
                raise ValueError("Invalid local assistant document record")
            identifier, content, metadata = record.get("id"), record.get("content"), record.get("metadata")
            if not isinstance(identifier, str) or not isinstance(content, str) or not isinstance(metadata, dict):
                raise ValueError("Invalid local assistant document record")
            if identifier in documents or index in mapping:
                raise ValueError("Duplicate local assistant document record")
            mapping[index] = identifier
            documents[identifier] = Document(page_content=content, metadata=metadata)
        index = faiss.read_index(str(target / "index.faiss"))
        if set(mapping) != set(range(index.ntotal)):
            raise ValueError("Local assistant vector index and documents do not match; rebuild the index.")
        return VectorIndex(index, [documents[mapping[i]] for i in range(index.ntotal)], embeddings)

    return (
        SimpleNamespace(create_chunks=create_chunks),
        SimpleNamespace(get_embedding_model=load_embedding_model),
        SimpleNamespace(load_pdf_files=load_pdf_files),
        SimpleNamespace(load_llm=load_llm, configure_model=configure_model),
        SimpleNamespace(CUSTOM_PROMPT_TEMPLATE=CUSTOM_PROMPT_TEMPLATE, set_custom_prompt=lambda text: text),
        SimpleNamespace(setup_qa_chain=RetrievalChain),
        SimpleNamespace(build_vector_db=build_vector_db, load_vector_db=load_vector_db),
    )
