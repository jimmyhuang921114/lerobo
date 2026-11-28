"""Serve the local workbench and decode episode metadata from folder selections."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import io
import json
import pyarrow.parquet as pq


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path not in ("/", "/preview.html"):
            return self.send_error(404)
        self.reply(200, Path(__file__).with_name("preview.html").read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path != "/episodes" or self.headers.get_content_type() != "application/octet-stream":
            return self.send_error(400)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 64 * 1024 * 1024:
                return self.send_error(413)
            shard = pq.ParquetFile(io.BytesIO(self.rfile.read(size)))
            fields = [key for key in shard.schema_arrow.names if key in ("episode_index", "length")
                      or key.startswith("videos/") and key.endswith(("/chunk_index", "/file_index", "/from_timestamp"))]
            rows = shard.read(columns=fields).to_pylist()
            self.reply(200, json.dumps(rows).encode(), "application/json")
        except (ValueError, OSError, TypeError):
            self.send_error(400, "Invalid episode metadata")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8874), Handler).serve_forever()
