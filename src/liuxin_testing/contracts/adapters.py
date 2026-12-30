"""Small compatibility boundary; no imports from another repository's tests."""

from collections import ChainMap
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile


class Metadata:
    name = "metadata"

    @contextmanager
    def mode(self, name):
        yield name

    def read_rtf(self, data, mode="subjects"):
        from liuxin_metadata.rtf import RtfOptions, read_metadata

        result = read_metadata(data, options=RtfOptions(subject_mode=mode)).metadata
        return dict(
            title=result.title,
            authors=list(result.authors or ()),
            subjects=list(result.subjects or ()),
            comments=result.comments,
        )

    def write_rtf(self, data, fields, mode="subjects"):
        from liuxin_metadata.rtf import RtfMetadata, RtfOptions, write_metadata

        return write_metadata(
            data, RtfMetadata(**fields), options=RtfOptions(subject_mode=mode)
        ).data

    def read_epub(self, data):
        from liuxin_metadata.epub import read_package

        result = read_package(data)
        with ZipFile(BytesIO(data)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        return result.opf_path, result.opf, tuple(result.diagnostics), members


class Alpha(Metadata):
    name = "alpha"

    @contextmanager
    def mode(self, name):
        from LiuXin_alpha.configuration import current_preferences, use_preferences

        with use_preferences(
            ChainMap({"read_subject_fields_as": name}, current_preferences())
        ):
            yield name

    def read_rtf(self, data, mode="subjects"):
        from LiuXin_alpha.metadata.file_sources.rtf import get_metadata
        from LiuXin_alpha.metadata.file_sources.subject_fields import subjects_of

        def values(raw):
            if raw is None:
                return []
            if isinstance(raw, str):
                return [raw]
            return list(raw)

        with self.mode(mode):
            result = get_metadata(BytesIO(data))
        comments = values(result.comments)
        return dict(
            title=result.title,
            authors=values(result.authors),
            subjects=values(subjects_of(result)),
            comments=comments[0] if comments else None,
        )

    def write_rtf(self, data, fields, mode="subjects"):
        from LiuXin_alpha.metadata.file_sources.rtf import set_metadata

        stream = BytesIO(data)
        with self.mode(mode):
            set_metadata(stream, SimpleNamespace(**fields))
        return stream.getvalue()

    def read_epub(self, data):
        from LiuXin_alpha.metadata.file_sources.epub import OCFZipReader

        reader = OCFZipReader(BytesIO(data))
        try:
            return (
                reader.opf_path,
                reader.read_bytes(reader.opf_path),
                tuple(reader.diagnostics),
                {name: reader.read_bytes(name) for name in reader.archive.namelist()},
            )
        finally:
            reader.archive.close()


def adapter(target):
    return {"metadata": Metadata, "alpha": Alpha}[target]()
