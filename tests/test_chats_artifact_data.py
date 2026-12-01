import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chats  # noqa: E402

UID = "fa3f1860-28f7-4845-b036-8ec9d87f0209"


def export(docs):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("artifacts/%s/data/documents.json" % UID, json.dumps({"documents": docs}))
    return zipfile.ZipFile(buf)


def doc(id, updated, verdict):
    return {"collection": "answers", "id": id, "created_at": "2026-11-27", "updated_at": updated, "data": {"verdict": verdict}}


class ArtifactData(unittest.TestCase):
    def test_merges_across_exports(self):
        with tempfile.TemporaryDirectory() as out:
            chats.OUT = out
            self.assertEqual(chats.artifact_data(export([doc("a", "1", "right"), doc("b", "1", "wrong")])), (1, 2))
            # A later export drops "b" and changes "a"; an older copy of "a" doesn't win.
            self.assertEqual(chats.artifact_data(export([doc("a", "2", "wrong")])), (1, 2))
            chats.artifact_data(export([doc("a", "1", "right")]))
            saved = json.load(open(os.path.join(out, "artifact_data", UID, "documents.json")))
            self.assertEqual({d["id"]: d["data"]["verdict"] for d in saved["documents"]}, {"a": "wrong", "b": "wrong"})


if __name__ == "__main__":
    unittest.main()
