import json
import os
import tarfile
import tempfile
import urllib.error
import urllib.request
from typing import Dict, List, Optional, TypedDict


class TarTreeNode(TypedDict):
    """Estructura interna que representa cada nodo del árbol jerárquico TAR."""
    _node_type: str
    _target: str
    _size: int
    _children: Dict[str, "TarTreeNode"]


EXTENSIONES_TAR: tuple[str, ...] = (".tar", ".tar.gz", ".tar.xz", ".tgz", ".tbz2")


def formatear_tamano(bytes_size: int | float) -> str:
    """Convierte una cantidad de bytes a una cadena legible (B, KB, MB, GB, TB)."""
    if bytes_size == 0:
        return "0 B"
    unidades: List[str] = ["B", "KB", "MB", "GB", "TB"]
    i: int = 0
    while bytes_size >= 1024 and i < len(unidades) - 1:
        bytes_size /= 1024.0
        i += 1
    if i == 0:
        return f"{int(bytes_size)} {unidades[i]}"
    return f"{bytes_size:.2f} {unidades[i]}"


def obtener_release_json(repo: str, tag: str = "", token: str = "") -> dict:
    """Obtiene la información de una release (por tag o la más reciente) desde la API de GitHub."""
    repo = repo.strip()
    if tag.strip():
        url = f"https://api.github.com/repos/{repo}/releases/tags/{tag.strip()}"
    else:
        url = f"https://api.github.com/repos/{repo}/releases/latest"

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "github-actions-tar-release-mapper",
    }
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def descargar_archivo(url: str, destino: str, token: str = "") -> None:
    """Descarga un archivo desde una URL hacia una ruta local."""
    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": "github-actions-tar-release-mapper",
    }
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp, open(destino, "wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)


def procesar_archivo_tar(file_path: str, release_label: str) -> Optional[str]:
    """Analiza un archivo TAR y genera su reporte TXT. Devuelve la ruta del reporte."""
    nombre_base: str = os.path.basename(file_path)
    tamano_contenedor_bytes: int = os.path.getsize(file_path)
    tamano_contenedor_str: str = formatear_tamano(tamano_contenedor_bytes)

    print(f"\nAnalizando estructura avanzada y tamaños de '{nombre_base}' ({tamano_contenedor_str})...")

    try:
        with tarfile.open(file_path, "r:*") as tar:
            members: List[tarfile.TarInfo] = tar.getmembers()
            total_elements: int = len(members)

            stats: Dict[str, int] = {
                "dir": 0,
                "file": 0,
                "symlink": 0,
                "hardlink": 0,
                "other": 0,
            }
            total_bytes_internos: int = 0
            tree: Dict[str, TarTreeNode] = {}

            for member in members:
                name: str = member.name.strip("/")
                if not name:
                    continue
                parts: List[str] = name.split("/")
                current_children: Dict[str, TarTreeNode] = tree

                for i, part in enumerate(parts):
                    is_last: bool = i == len(parts) - 1

                    if is_last:
                        if member.isdir():
                            n_type: str = "dir"
                            stats["dir"] += 1
                        elif member.issym():
                            n_type = "symlink"
                            stats["symlink"] += 1
                        elif member.islnk():
                            n_type = "hardlink"
                            stats["hardlink"] += 1
                        elif member.isfile():
                            n_type = "file"
                            stats["file"] += 1
                        else:
                            n_type = "other"
                            stats["other"] += 1

                        target_val: str = getattr(member, "linkname", "")
                        file_size: int = member.size if member.isfile() else 0
                        total_bytes_internos += file_size

                        if part not in current_children:
                            current_children[part] = {
                                "_node_type": n_type,
                                "_target": target_val,
                                "_size": file_size,
                                "_children": {},
                            }
                        else:
                            current_children[part]["_node_type"] = n_type
                            current_children[part]["_target"] = target_val
                            current_children[part]["_size"] = file_size
                    else:
                        if part not in current_children:
                            current_children[part] = {
                                "_node_type": "dir",
                                "_target": "",
                                "_size": 0,
                                "_children": {},
                            }
                        else:
                            if current_children[part]["_node_type"] != "dir":
                                current_children[part]["_node_type"] = "dir"

                        current_children = current_children[part]["_children"]

            def construir_arbol(
                children_dict: Dict[str, TarTreeNode], prefix: str = ""
            ) -> List[str]:
                """Construye recursivamente las líneas visuales del árbol de directorios."""
                lines: List[str] = []
                items: List[str] = sorted(
                    children_dict.keys(),
                    key=lambda x: (0 if children_dict[x]["_node_type"] == "dir" else 1, x.lower()),
                )

                for i, item in enumerate(items):
                    is_last: bool = i == len(items) - 1
                    connector: str = "└── " if is_last else "├── "

                    node: TarTreeNode = children_dict[item]
                    n_type: str = node["_node_type"]
                    target: str = node["_target"]
                    size: int = node.get("_size", 0)

                    if n_type == "dir":
                        display_name: str = item + "/"
                    elif n_type == "symlink":
                        display_name = f"{item} -> {target}"
                    elif n_type == "hardlink":
                        display_name = f"{item} [hardlink -> {target}]"
                    elif n_type == "file":
                        tamano_formateado: str = formatear_tamano(size)
                        display_name = f"{item}  ({tamano_formateado})"
                    else:
                        display_name = item

                    lines.append(prefix + connector + display_name)

                    if n_type == "dir" and node["_children"]:
                        extension: str = "    " if is_last else "│   "
                        lines.extend(construir_arbol(node["_children"], prefix + extension))
                return lines

            arbol_lineas: List[str] = construir_arbol(tree)
            tamano_internos_str: str = formatear_tamano(total_bytes_internos)

            header: List[str] = [
                "=" * 60,
                f"MAPA JERÁRQUICO AVANZADO CON TAMAÑOS: {nombre_base}",
                f"Release analizada: {release_label}",
                f"Tamaño del archivo analizado: {tamano_contenedor_str} ({tamano_contenedor_bytes:,} bytes)",
                f"Tamaño total contenido (descomprimido): {tamano_internos_str} ({total_bytes_internos:,} bytes)",
                f"Total de elementos analizados: {total_elements}",
                f" ├── Directorios: {stats['dir']}",
                f" ├── Archivos regulares: {stats['file']}",
                f" ├── Enlaces simbólicos (Symlinks): {stats['symlink']}",
                f" ├── Enlaces físicos (Hardlinks): {stats['hardlink']}",
                f" └── Otros elementos especiales: {stats['other']}",
                "=" * 60,
                "",
            ]

            contenido_completo: List[str] = header + arbol_lineas

            print("\n" + "\n".join(contenido_completo[:150]))
            if len(contenido_completo) > 150:
                print(
                    f"\n... [Vista previa truncada. El archivo completo tiene {len(contenido_completo)} líneas] ...\n"
                )

            output_file: str = f"mapa_avanzado_{nombre_base}.txt"
            with open(output_file, "w", encoding="utf-8") as f:
                f.write("\n".join(contenido_completo))

            print(f"¡Estructura y tamaños generados exitosamente en '{output_file}'!")
            return output_file

    except Exception as e:
        print(f"Ocurrió un error al procesar '{nombre_base}': {e}")
        return None


def mapear_release_tar() -> None:
    """Obtiene los assets TAR de una release pública en GitHub y genera sus reportes."""
    target_repo = os.environ.get("TARGET_REPO", "").strip()
    target_tag = os.environ.get("TARGET_TAG", "").strip()
    target_asset = os.environ.get("TARGET_ASSET", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()

    if not target_repo or "/" not in target_repo:
        print("Error: Debes indicar TARGET_REPO con el formato 'propietario/repositorio'.")
        raise SystemExit(1)

    try:
        release_data = obtener_release_json(target_repo, target_tag, token)
    except urllib.error.HTTPError as e:
        print(f"Error al consultar la release en GitHub ({e.code}): {e.reason}")
        raise SystemExit(1)
    except Exception as e:
        print(f"Error de red al consultar GitHub: {e}")
        raise SystemExit(1)

    release_tag = release_data.get("tag_name") or target_tag or "latest"
    release_label = f"{target_repo} @ {release_tag}"
    assets: List[dict] = release_data.get("assets", [])

    if not assets:
        print(f"La release '{release_label}' no tiene assets adjuntos.")
        return

    if target_asset:
        assets_filtrados = [a for a in assets if a.get("name") == target_asset]
        if not assets_filtrados:
            print(f"No se encontró un asset llamado '{target_asset}' en '{release_label}'.")
            print("Assets disponibles:", [a.get("name") for a in assets])
            raise SystemExit(1)
    else:
        assets_filtrados = [
            a for a in assets if str(a.get("name", "")).lower().endswith(EXTENSIONES_TAR)
        ]

    if not assets_filtrados:
        print(f"No se encontraron archivos TAR en los assets de '{release_label}'.")
        print("Assets disponibles:", [a.get("name") for a in assets])
        return

    print(f"Release encontrada: {release_label} | Archivos TAR a mapear: {len(assets_filtrados)}")

    generados: List[str] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for asset in assets_filtrados:
            nombre = asset["name"]
            url_descarga = asset["browser_download_url"]
            ruta_local = os.path.join(tmpdir, nombre)

            print(f"\nDescargando '{nombre}'...")
            descargar_archivo(url_descarga, ruta_local, token)

            reporte = procesar_archivo_tar(ruta_local, release_label)
            if reporte:
                generados.append(reporte)

    print(f"\nProceso terminado. Reportes generados: {len(generados)}")


if __name__ == "__main__":
    mapear_release_tar()
