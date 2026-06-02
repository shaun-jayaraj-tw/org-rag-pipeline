import os
from azure.storage.blob import BlobServiceClient


class BlobSourceClient:
    def __init__(self):
        self.container = os.environ.get("STORAGE_CONTAINER_INPUT", "input-files")
        # Uses a connection string — no RBAC role assignment required.
        # A Contributor can retrieve this via: az storage account show-connection-string
        self.service = BlobServiceClient.from_connection_string(
            os.environ["STORAGE_CONNECTION_STRING"]
        )

    def list_files(self) -> list[str]:
        container_client = self.service.get_container_client(self.container)
        return [b.name for b in container_client.list_blobs()]

    def download_file(self, file_name: str) -> bytes:
        blob_client = self.service.get_blob_client(self.container, file_name)
        return blob_client.download_blob().readall()

    def upload_file(self, container_name: str, file_name: str, data: bytes) -> None:
        blob_client = self.service.get_blob_client(container_name, file_name)
        blob_client.upload_blob(data, overwrite=True)

    def get_blob_url(self, file_name: str) -> str:
        account_name = self.service.account_name
        return f"https://{account_name}.blob.core.windows.net/{self.container}/{file_name}"
