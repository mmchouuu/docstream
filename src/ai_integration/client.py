"""Minimal Gemini File Search REST client; credentials stay in headers."""

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

BASE = "https://generativelanguage.googleapis.com"
API = BASE + "/v1beta/"


class AIError(RuntimeError):
    def __init__(self, message: str, status_code: Optional[int] = None,
                 operation_failed: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.operation_failed = operation_failed


class AIClient:
    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise ValueError("AI_API_KEY is required.")
        self.api_key = api_key

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        headers = {"x-goog-api-key": self.api_key, **kwargs.pop("headers", {})}
        try:
            response = requests.request(method, url, headers=headers, timeout=60, **kwargs)
        except requests.RequestException:
            raise AIError("Gemini connection failed; retry the command.") from None
        if not response.ok:
            try:
                message = response.json().get("error", {}).get("message", "")
            except ValueError:
                message = ""
            raise AIError(f"Gemini HTTP {response.status_code}: {str(message).replace(self.api_key, '[REDACTED]')[:250]}", response.status_code)
        return response

    @staticmethod
    def _resource(name: str, kind: str) -> str:
        pattern = r"fileSearchStores/[\w-]+" if kind == "store" else r"fileSearchStores/[\w-]+/documents/[\w-]+"
        if not re.fullmatch(pattern, name):
            raise ValueError(f"Invalid File Search {kind} resource: {name!r}")
        return name

    def create_vector_store(self, name: str = "DocStream") -> str:
        return self._request("POST", API + "fileSearchStores", json={"displayName": name}).json()["name"]

    def get_store(self, name: str) -> Dict[str, Any]:
        return self._request("GET", API + self._resource(name, "store")).json()

    def get_document(self, name: str) -> Dict[str, Any]:
        return self._request("GET", API + self._resource(name, "document")).json()

    def upload_file(self, file_path: Path) -> str:
        data = file_path.read_bytes()
        start = self._request(
            "POST", BASE + "/upload/v1beta/files",
            headers={"X-Goog-Upload-Protocol": "resumable",
                     "X-Goog-Upload-Command": "start",
                     "X-Goog-Upload-Header-Content-Length": str(len(data)),
                     "X-Goog-Upload-Header-Content-Type": "text/markdown"},
            json={"file": {"displayName": file_path.name}},
        )
        upload_url = start.headers.get("X-Goog-Upload-URL", "")
        if not upload_url.startswith(BASE + "/"):
            raise AIError("Invalid Gemini upload URL.")
        result = self._request(
            "POST", upload_url, data=data,
            headers={"X-Goog-Upload-Offset": "0",
                     "X-Goog-Upload-Command": "upload, finalize",
                     "Content-Type": "text/markdown"},
        ).json()
        return result["file"]["name"]

    def start_import(
        self, vector_store_id: str, file_id: str, metadata: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        store = self._resource(vector_store_id, "store")
        if not re.fullmatch(r"files/[\w-]+", file_id):
            raise ValueError("Invalid uploaded file resource.")
        return self._request("POST", API + store + ":importFile", json={
            "fileName": file_id,
            "customMetadata": [{"key": key, "stringValue": value}
                               for key, value in (metadata or {}).items()],
            "chunkingConfig": {"whiteSpaceConfig": {
                "maxTokensPerChunk": 200, "maxOverlapTokens": 20,
            }},
        }).json()

    def attach_to_vector_store(self, vector_store_id: str, file_id: str) -> str:
        return self.finish_import(vector_store_id, self.start_import(vector_store_id, file_id))

    def finish_import(self, store: str, operation: Dict[str, Any]) -> str:
        self._resource(store, "store")
        deadline = time.monotonic() + 180
        while not operation.get("done"):
            name = operation.get("name", "")
            if not name.startswith(store + "/") or ".." in name:
                raise AIError("Invalid indexing operation resource.")
            if time.monotonic() >= deadline:
                raise AIError("Indexing timed out; check the operation before retrying.")
            time.sleep(1)
            operation = self._request("GET", API + name).json()
        if operation.get("error"):
            raise AIError("Gemini indexing failed.", operation["error"].get("code"), operation_failed=True)
        document = operation.get("response", {}).get("documentName")
        if not document:
            raise AIError("Indexing did not return a document resource.")
        if "/" not in document:
            document = store + "/documents/" + document
        elif document.startswith("documents/"):
            document = store + "/" + document
        self.wait_document(document)
        return document

    def wait_document(self, document: str) -> Dict[str, Any]:
        deadline = time.monotonic() + 180
        while True:
            result = self.get_document(document)
            if result.get("state") == "STATE_ACTIVE":
                return result
            if result.get("state") == "STATE_FAILED":
                raise AIError("Document indexing failed.", 400, operation_failed=True)
            if time.monotonic() >= deadline:
                raise AIError("Document did not become ACTIVE.")
            time.sleep(1)

    def find_document(self, store: str, article_id: str, checksum: str) -> Optional[str]:
        for document in self.list_documents(store):
            metadata = {item["key"]: item.get("stringValue")
                        for item in document.get("customMetadata", [])}
            if (metadata.get("article_id") == article_id
                    and metadata.get("content_hash") == checksum
                    and document.get("state") != "STATE_FAILED"):
                return document["name"]
        return None

    def list_documents(self, store: str) -> List[Dict[str, Any]]:
        self._resource(store, "store")
        token = None
        documents = []
        while True:
            params = {"pageSize": 20}
            if token:
                params["pageToken"] = token
            page = self._request("GET", API + store + "/documents", params=params).json()
            documents.extend(page.get("documents", []))
            token = page.get("nextPageToken")
            if not token:
                return documents

    def index_file(self, file_path: Path, store: str) -> str:
        temporary_file = self.upload_file(file_path)
        # The persistent index is the imported Document, not this temporary File.
        return self.attach_to_vector_store(store, temporary_file)

    def delete_file(self, file_id: str) -> None:
        if re.fullmatch(r"files/[\w-]+", file_id):
            url = API + file_id
        else:
            url = API + self._resource(file_id, "document")
        try:
            self._request("DELETE", url, params={"force": "true"})
        except AIError as error:
            if error.status_code != 404:
                raise

    def answer(
        self, question: str, store: str, articles: Dict[str, Any],
        model: str = "gemini-2.5-flash", history: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        from src.ai_integration.assistant import SYSTEM_PROMPT
        self._resource(store, "store")
        if not re.fullmatch(r"gemini-[a-zA-Z0-9.-]+", model):
            raise ValueError("Invalid Gemini model.")
        contents = [
            {"role": "user" if msg["role"] == "user" else "model",
             "parts": [{"text": msg["content"]}]}
            for msg in (history or [])
        ]
        contents.append({"role": "user", "parts": [{"text": question}]})
        result = self._request("POST", API + f"models/{model}:generateContent", json={
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": contents,
            "tools": [{"fileSearch": {"fileSearchStoreNames": [store]}}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 1600},
        }).json()
        candidate = (result.get("candidates") or [{}])[0]
        text = "".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", [])
                       if not part.get("thought"))
        grounding = candidate.get("groundingMetadata", {})
        sources = []
        for chunk in grounding.get("groundingChunks", []):
            context = chunk.get("retrievedContext", {})
            for article in articles.values():
                if (context.get("uri") == article["source_url"]
                        or (context.get("title") and context["title"] in
                            (article["filename"], article.get("remote_title")))
                        or (context.get("uri") and context["uri"] == article.get("document_name"))):
                    if article["source_url"] not in sources:
                        sources.append(article["source_url"])
        if not text or not sources:
            text = "I couldn't find enough information in the uploaded documentation."
            sources = []
        else:
            text = re.sub(r'(?im)^[ \t]*(?:[-*] )?Article URL:.*(?:\n|$)', '', text).strip()
            # Do not display an invented document link even if the answer was
            # grounded. Citations below are resolved from retrieval metadata.
            text = re.sub(
                r'\[([^\]]+)\]\((https?://[^)\s]+)\)',
                lambda match: match.group(0) if match.group(2) in sources else match.group(1),
                text,
            )
            if len(re.findall(r"(?m)^\s*[-*]\s+", text)) > 5:
                text = "Please see the article for the full instructions."
            text += "\n\n" + "\n".join("Article URL: " + url for url in sources[:3])
        return {"text": text, "citations": sources[:3],
                "grounding_metadata": grounding, "usage": result.get("usageMetadata", {})}
