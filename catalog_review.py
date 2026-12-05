"""Bounded, paced official HTTP evidence cache for explicit offline catalog review.

The live PDF endpoint continues to fetch fresh bytes and check its approved hash.
This cache belongs only to the maintenance caller; it never serves private PDFs.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time

import requests

from catalog_links import fetch
from catalog_import import MAX_FILE


class ReviewFetcher:
    def __init__(self, directory, delay=.3, retries=1, ttl=3600):
        self.directory = Path(directory).expanduser().resolve()
        if any((p / '.git').is_file() or (p / '.git/HEAD').is_file()
               for p in (self.directory, *self.directory.parents)):
            raise ValueError('HTTP evidence must remain outside Git.')
        if not 0 <= retries <= 2 or not .1 <= delay <= 5 or not 0 < ttl <= 3600:
            raise ValueError('Invalid bounded review HTTP policy.')
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.delay, self.retries, self.ttl = delay, retries, ttl
        self.lock = threading.Lock()
        self.next_start = 0
        self.evidence = {}

    def __call__(self, url, max_size=MAX_FILE):
        key = hashlib.sha256(url.encode()).hexdigest()
        metadata, body = self.directory / (key + '.json'), self.directory / (key + '.bin')
        try:
            saved = json.loads(metadata.read_text())
            data = body.read_bytes()
            if (saved['url'] == url and 0 <= time.time() - saved['fetched_epoch'] <= self.ttl
                and len(data) <= max_size and hashlib.sha256(data).hexdigest() == saved['sha256']):
                self.evidence[url] = {**saved, 'cache_hit': True}
                return saved['final'], data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        for attempt in range(self.retries + 1):
            with self.lock:
                time.sleep(max(0, self.next_start - time.monotonic()))
                self.next_start = time.monotonic() + self.delay
            try:
                final, data = fetch(url, max_size)
                record = dict(url=url, final=final, sha256=hashlib.sha256(data).hexdigest(),
                              fetched_epoch=time.time(), fetched_at=datetime.now(timezone.utc).isoformat(),
                              attempts=attempt + 1, bytes=len(data))
                body.write_bytes(data)
                metadata.write_text(json.dumps(record))
                body.chmod(0o600)
                metadata.chmod(0o600)
                self.evidence[url] = {**record, 'cache_hit': False}
                return final, data
            except requests.RequestException as error:
                status = error.response.status_code if error.response is not None else None
                retryable = status is None or status in (408, 429, 500, 502, 503, 504)
                self.evidence[url] = dict(url=url, attempts=attempt + 1, http_status=status,
                                          error=type(error).__name__)
                if not retryable or attempt == self.retries:
                    raise
