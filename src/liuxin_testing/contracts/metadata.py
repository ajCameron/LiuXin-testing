"""Additive RTF/EPUB container pilot. Original host/package suites stay intact."""

import io
import unittest
import zipfile

from .adapters import adapter


def epub(path="OPS/世界.opf", missing_mimetype=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        if not missing_mimetype:
            archive.writestr("mimetype", b"application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            (
                '<container version="1.0"><rootfiles><rootfile full-path="'
                + path
                + '" media-type="application/oebps-package+xml"/></rootfiles></container>'
            ).encode(),
        )
        archive.writestr(path, "<package>世界</package>".encode())
        archive.writestr("unrelated.bin", b"unchanged\x00\xff")
    return output.getvalue()


def suite(target):
    api = adapter(target)

    class SharedMetadata(unittest.TestCase):
        def test_rtf_unicode_roundtrip_body_and_original(self):
            original = rb"{\rtf1\ansi BODY\par unchanged}"
            fields = dict(
                title="Καλημέρα 😀 {title} \\ test",
                authors=("Alice", "Боб"),
                comments="こんにちは",
                subjects=("Sea stories",),
            )
            result = api.write_rtf(original, fields)
            self.assertTrue(result.endswith(rb"BODY\par unchanged}"))
            self.assertNotIn(b"\\info", original)
            actual = api.read_rtf(result)
            for key in ("title", "comments"):
                self.assertEqual(actual[key], fields[key])
            self.assertEqual(actual["authors"], list(fields["authors"]))

        def test_rtf_subject_modes(self):
            source = rb"{\rtf1{\info{\title Title}{\subject Sea}}BODY}"
            for mode in ("subjects", "calibre"):
                result = api.read_rtf(source, mode)
                self.assertEqual(result["title"], "Title")
                self.assertEqual(
                    result["comments"], None if mode == "subjects" else "Sea"
                )

        def test_rtf_partial_update(self):
            source = rb"{\rtf1{\info{\title Old}{\author Alice}}BODY}"
            result = api.write_rtf(source, {"title": "New"})
            self.assertEqual(api.read_rtf(result)["title"], "New")
            self.assertEqual(api.read_rtf(result)["authors"], ["Alice"])
            self.assertTrue(result.endswith(b"BODY}"))

        def test_rtf_malformed_rejected_without_mutation(self):
            source = b"not RTF"
            from liuxin_metadata.rtf import RtfFormatError

            with self.assertRaises(RtfFormatError):
                api.read_rtf(source)
            if target == "metadata":
                with self.assertRaises(RtfFormatError):
                    api.write_rtf(source, {"title": "New"})
            else:
                self.assertIn(rb"\title New", api.write_rtf(source, {"title": "New"}))
            self.assertEqual(source, b"not RTF")

        def test_rtf_missing_title_expected_adapter_default(self):
            result = api.read_rtf(rb"{\rtf1 BODY}")
            if target == "metadata":
                self.assertIsNone(result["title"])
            else:
                from LiuXin_alpha.metadata.file_sources.rtf import _default_metadata

                self.assertEqual(result["title"], _default_metadata().title)

        def test_epub_unicode_package_and_unrelated_members(self):
            source = epub()
            snapshot = bytes(source)
            path, package, diagnostics, members = api.read_epub(source)
            self.assertEqual(path, "OPS/世界.opf")
            self.assertEqual(package, "<package>世界</package>".encode())
            self.assertEqual(diagnostics, ())
            self.assertEqual(members["unrelated.bin"], b"unchanged\x00\xff")
            self.assertEqual(source, snapshot)

        def test_epub_diagnostics(self):
            self.assertTrue(api.read_epub(epub(missing_mimetype=True))[2])
            self.assertEqual(api.read_epub(epub())[2], ())

        def test_epub_malformed(self):
            from liuxin_metadata._epub import EPubException

            with self.assertRaises(EPubException):
                api.read_epub(b"not zip")

    SharedMetadata.__name__ = "SharedMetadata_" + target
    return unittest.defaultTestLoader.loadTestsFromTestCase(SharedMetadata)
