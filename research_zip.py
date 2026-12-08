"""Write reproducible ZIP members and their file metadata."""

import hashlib
import json
import os
import shutil
from zipfile import ZIP_DEFLATED, ZipInfo


def artifact_info(name, stream, archive, *, compression=ZIP_DEFLATED):
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    stream.seek(0)
    info = ZipInfo(name)
    info.compress_type = compression
    with archive.open(info, mode='w') as entry:
        shutil.copyfileobj(stream, entry, length=65536)
    return {'file': name, 'sha256': digest, 'bytes': size}


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8', 'backslashreplace')
