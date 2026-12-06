"""Generate a registry-keyed WiX component per per-user installation folder."""

import argparse
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid5
from xml.etree.ElementTree import Element, ElementTree, SubElement, indent

NAMESPACE = UUID("b572761e-9359-4cb2-929f-ac198fa2ec5f")
WIX = "http://wixtoolset.org/schemas/v4/wxs"


def identifier(name, relative):
    return name + sha256(relative.encode()).hexdigest()[:32]


def add_directory(root, directory, parent, components):
    relative = directory.relative_to(root).as_posix().lower()
    name = "INSTALLFOLDER" if directory == root else identifier("Dir", relative)
    element = parent if directory == root else SubElement(parent,"Directory",Id=name,Name=directory.name)
    component_id = identifier("Component", relative)
    component = SubElement(element,"Component",Id=component_id,Guid="{" + str(uuid5(NAMESPACE, relative)) + "}")
    SubElement(components,"ComponentRef",Id=component_id)
    SubElement(component,"RegistryValue",Root="HKCU",Key=r"Software\TerraScope AI Preview\PackageFiles",
               Name=component_id,Type="integer",Value="1",KeyPath="yes")
    SubElement(component,"RemoveFolder",Id=identifier("Remove", relative),On="uninstall")
    for path in sorted(directory.iterdir()):
        if path.resolve() != path:
            raise ValueError(f"Redirected file in preview: {path.relative_to(root)}")
        if path.is_dir():
            add_directory(root,path,element,components)
        elif path.is_file():
            member = path.relative_to(root).as_posix().lower()
            file_id = "TerraScopeHost" if member == "terrascopeai.exe" else identifier("File",member)
            SubElement(component,"File",Id=file_id,Source=str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    if not (bundle / "SHA256SUMS.txt").is_file() or not (bundle / "TerraScopeAI.exe").is_file():
        parser.error("Use the assembled preview folder.")
    document = Element("Wix",xmlns=WIX)
    fragment = SubElement(document,"Fragment")
    reference = SubElement(fragment,"DirectoryRef",Id="INSTALLFOLDER")
    components = SubElement(fragment,"ComponentGroup",Id="PreviewFiles")
    add_directory(bundle,bundle,reference,components)
    indent(document)
    ElementTree(document).write(args.output,encoding="utf-8",xml_declaration=True)


if __name__ == "__main__":
    main()
