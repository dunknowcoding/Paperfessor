"""Verify the wheel and source archive that CI is about to upload."""
import ast
import os
import tarfile
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


def validate(package: bytes, meta: bytes, version: str) -> None:
    info = BytesParser().parsebytes(package, headersonly=True)
    if info["Name"] != "paperfessor" or info["Version"] != version:
        raise ValueError("Distribution metadata disagrees with pyproject.toml")
    values = [
        ast.literal_eval(node.value)
        for node in ast.parse(meta).body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "__version__"
    ]
    if values != [version]:
        raise ValueError("Installed version disagrees with pyproject.toml")


def main() -> None:
    version = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/") and ref != f"refs/tags/v{version}":
        raise ValueError("Tag disagrees with package version")
    root = f"paperfessor-{version}"
    wheel, = Path("dist").glob("*.whl")
    source, = Path("dist").glob("*.tar.gz")
    with ZipFile(wheel) as z:
        validate(z.read(f"{root}.dist-info/METADATA"), z.read("paperfessor/_meta.py"), version)
        if not any(n.startswith("paperfessor/Skill/") and n.endswith(".md") for n in z.namelist()):
            raise ValueError("No bundled skills")
    with tarfile.open(source) as tar:
        validate(tar.extractfile(f"{root}/PKG-INFO").read(),
                 tar.extractfile(f"{root}/paperfessor/_meta.py").read(), version)
    print(f"Verified wheel and source distribution for {version}")


if __name__ == "__main__":
    main()
