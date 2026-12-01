"""
ZIP文件存储服务
用于管理项目的ZIP文件持久化存储
"""

import json
import os
import shutil
import tempfile
from collections.abc import Iterable
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path
from typing import Optional
from datetime import datetime, timezone

from app.core.config import settings


def get_zip_storage_path() -> Path:
    """获取ZIP文件存储目录"""
    path = Path(settings.ZIP_STORAGE_PATH)
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_valid_project_id(project_id: str) -> bool:
    """兼容旧项目 ID，但仅允许单个文件名组件。"""
    return (isinstance(project_id, str) and bool(project_id.strip()) and
            project_id not in (".", "..") and
            not any(c in "/\\:" or ord(c) < 32 or ord(c) == 127 for c in project_id))


def get_project_zip_path(project_id: str) -> Path:
    """获取项目ZIP文件路径"""
    if not is_valid_project_id(project_id):
        raise ValueError("无效的项目 ID")
    return get_zip_storage_path() / f"{project_id}.zip"


def get_project_zip_meta_path(project_id: str) -> Path:
    """获取项目ZIP文件元数据路径"""
    return get_project_zip_path(project_id).with_suffix(".meta")


def _read_metadata(path: Path) -> Optional[dict]:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def zip_id_aliases_existing_files(project_id: str) -> bool:
    """On case-insensitive filesystems two distinct DB IDs can name the same file."""
    archive = get_project_zip_path(project_id)
    sidecar = get_project_zip_meta_path(project_id)
    meta = _read_metadata(sidecar)
    if meta and meta.get("project_id") == project_id:
        return False
    paths = [p for p in (archive, sidecar) if os.path.lexists(p)]
    if not paths:
        return False
    names = set(os.listdir(archive.parent))
    return any(path.name not in names for path in paths)


@contextmanager
def _atomic_file(path: Path, mode: str):
    # 替换目录项，避免写入旧文件或符号链接的目标。
    tmp = tempfile.NamedTemporaryFile(mode=mode, dir=path.parent, delete=False)
    try:
        with tmp:
            yield tmp
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


async def save_project_zip(project_id: str, file_path: str, original_filename: str,
                           owner_id: Optional[str] = None) -> dict:
    """
    保存项目ZIP文件
    
    Args:
        project_id: 项目ID
        file_path: 临时文件路径
        original_filename: 原始文件名
        
    Returns:
        文件元数据
    """
    target_path = get_project_zip_path(project_id)
    meta_path = get_project_zip_meta_path(project_id)
    if zip_id_aliases_existing_files(project_id):
        raise ValueError("此项目 ID 与已有 ZIP 文件冲突")
    
    # 复制文件到存储目录
    with open(file_path, "rb") as source, _atomic_file(target_path, "wb") as dest:
        shutil.copyfileobj(source, dest)
        file_size = dest.tell()
    
    # 保存元数据
    meta = {
        "original_filename": original_filename,
        "file_size": file_size,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "project_id": project_id,
        "owner_id": owner_id,
    }
    
    with _atomic_file(meta_path, "w") as f:
        json.dump(meta, f)
    
    print(f"✓ ZIP文件已保存: {project_id} ({file_size / 1024 / 1024:.2f} MB)")
    
    return meta


async def load_project_zip(project_id: str, owner_id: Optional[str] = None) -> Optional[str]:
    """Only open attachments for the owner of an authorized project row."""
    if not owner_id or await get_project_zip_meta(project_id, owner_id) is None:
        return None
    return str(get_project_zip_path(project_id))


@asynccontextmanager
async def open_project_zip(project_id: str, owner_id: str):
    """Keep the verified inode open if a project is deleted and its ID reused."""
    if not owner_id or not is_valid_project_id(project_id):
        raise FileNotFoundError("项目没有已存储的 ZIP 文件")
    path = get_project_zip_path(project_id)
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("项目没有已存储的 ZIP 文件")
    with path.open("rb") as archive:
        if (await get_project_zip_meta(project_id, owner_id) is None or
                not os.path.samestat(os.fstat(archive.fileno()), path.stat(follow_symlinks=False))):
            raise FileNotFoundError("项目没有已存储的 ZIP 文件")
        yield archive


async def get_project_zip_meta(project_id: str, owner_id: Optional[str] = None) -> Optional[dict]:
    """
    获取项目ZIP文件元数据
    
    Args:
        project_id: 项目ID
        
    Returns:
        元数据字典，如果不存在返回None
    """
    if not is_valid_project_id(project_id):
        return None
    archive = get_project_zip_path(project_id)
    meta_path = get_project_zip_meta_path(project_id)
    
    if archive.is_symlink() or not archive.is_file():
        return None
    meta = _read_metadata(meta_path)
    if not meta or meta.get("project_id") != project_id:
        return None
    if "owner_id" in meta:
        return meta if meta["owner_id"] == owner_id else None
    # Old sidecars predate owner_id. Callers must supply the owner from the DB row.
    return meta if owner_id else None


@contextmanager
def stage_project_zip_deletions(project_ids: Iterable[str]):
    """Unlink attachments from their IDs under the DB row lock and restore on rollback."""
    with ExitStack() as cleanup, ExitStack() as rollback:
        staging = None
        for project_id in project_ids:
            if not is_valid_project_id(project_id) or zip_id_aliases_existing_files(project_id):
                continue
            for path in (get_project_zip_meta_path(project_id), get_project_zip_path(project_id)):
                if not path.is_symlink():
                    if not path.exists():
                        continue
                    if not path.is_file():
                        raise ValueError("无效的项目 ZIP 存储路径")
                if staging is None:
                    staging = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=path.parent)))
                backup = staging / path.name
                path.replace(backup)
                rollback.callback(backup.replace, path)
        yield
        rollback.pop_all()


async def delete_project_zip(project_id: str) -> bool:
    """
    删除项目ZIP文件
    
    Args:
        project_id: 项目ID
        
    Returns:
        是否成功删除
    """
    if not is_valid_project_id(project_id) or zip_id_aliases_existing_files(project_id):
        return False
    zip_path = get_project_zip_path(project_id)
    meta_path = get_project_zip_meta_path(project_id)
    
    deleted = False
    
    if zip_path.is_symlink() or zip_path.exists():
        os.remove(zip_path)
        deleted = True
        print(f"✓ 已删除ZIP文件: {project_id}")
    
    if meta_path.is_symlink() or meta_path.exists():
        os.remove(meta_path)
    
    return deleted


async def has_project_zip(project_id: str, owner_id: Optional[str] = None) -> bool:
    """
    检查项目是否有ZIP文件
    
    Args:
        project_id: 项目ID
        
    Returns:
        是否存在ZIP文件
    """
    return await load_project_zip(project_id, owner_id) is not None
