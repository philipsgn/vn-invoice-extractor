# -*- coding: utf-8 -*-
"""
Folder Service - Hierarchical folder tree with parent_id, path computation,
cycle prevention (cannot move parent into its descendant), soft delete & restore,
and smart folders dynamic badge counts.
"""
import uuid
from datetime import datetime
from typing import List, Dict, Optional, Any
from src.database import get_db_cursor

class FolderError(Exception):
    pass

class FolderService:
    @staticmethod
    def get_smart_folders_badges(workspace_id: str) -> Dict[str, int]:
        """Compute real dynamic badge counts for smart folders directly from DB."""
        with get_db_cursor(commit=False) as cur:
            # 1. All documents count
            cur.execute("""
                SELECT COUNT(*) as cnt FROM documents 
                WHERE workspace_id = ? AND deleted_at IS NULL
            """, (workspace_id,))
            all_cnt = cur.fetchone()["cnt"]

            # 2. GTGT & Sales invoices count (aligned with DocumentService category taxonomy)
            cur.execute("""
                SELECT COUNT(*) as cnt FROM documents 
                WHERE workspace_id = ? AND deleted_at IS NULL 
                  AND (
                    doc_type IN ('invoice_image', 'invoice_pdf_scan', 'invoice_pdf_digital', 'invoice_xml', 'gtgt_invoice', 'sales_invoice')
                    OR doc_type LIKE '%invoice%'
                  )
            """, (workspace_id,))
            gtgt_cnt = cur.fetchone()["cnt"]

            # 3. Excel Spreadsheets count
            cur.execute("""
                SELECT COUNT(*) as cnt FROM documents 
                WHERE workspace_id = ? AND deleted_at IS NULL 
                  AND (doc_type IN ('spreadsheet', 'excel_table') OR filename LIKE '%.xlsx' OR filename LIKE '%.xls' OR filename LIKE '%.csv')
            """, (workspace_id,))
            excel_cnt = cur.fetchone()["cnt"]

            # 4. Needs Review count (aligned with Explorer KPI pending_count; excludes docx_knowledge extracted)
            cur.execute("""
                SELECT COUNT(*) as cnt FROM documents 
                WHERE workspace_id = ? AND deleted_at IS NULL 
                  AND (
                    status IN ('uploaded', 'needs_review')
                    OR (status = 'extracted' AND COALESCE(doc_type, '') NOT IN ('docx_knowledge', 'pdf_knowledge', 'internal_doc'))
                  )
            """, (workspace_id,))
            review_cnt = cur.fetchone()["cnt"]

            return {
                "all": all_cnt,
                "gtgt": gtgt_cnt,
                "excel": excel_cnt,
                "review": review_cnt
            }

    @staticmethod
    def get_workspace_folder_summary(workspace_id: str) -> Dict[str, int]:
        """Return total, root (folder_id IS NULL), and foldered document counts for a workspace."""
        with get_db_cursor(commit=False) as cur:
            cur.execute("""
                SELECT
                    COUNT(*) AS total_documents_count,
                    SUM(CASE WHEN folder_id IS NULL THEN 1 ELSE 0 END) AS root_documents_count,
                    SUM(CASE WHEN folder_id IS NOT NULL THEN 1 ELSE 0 END) AS foldered_documents_count
                FROM documents
                WHERE workspace_id = ? AND deleted_at IS NULL
            """, (workspace_id,))
            row = cur.fetchone()
            return {
                "total_documents_count": int(row["total_documents_count"] or 0),
                "root_documents_count": int(row["root_documents_count"] or 0),
                "foldered_documents_count": int(row["foldered_documents_count"] or 0),
            }

    @staticmethod
    def list_folders(workspace_id: str, include_deleted: bool = False) -> List[Dict[str, Any]]:
        """List all custom hierarchical folders with direct and recursive descendant document counts."""
        del_clause = "" if include_deleted else "AND f.deleted_at IS NULL"
        with get_db_cursor(commit=False) as cur:
            cur.execute(f"""
                SELECT f.id, f.parent_id, f.name, f.path, f.icon, f.deleted_at,
                       (SELECT COUNT(*) FROM documents d WHERE d.folder_id = f.id AND d.deleted_at IS NULL) as direct_documents_count
                FROM folders f
                WHERE f.workspace_id = ? {del_clause}
                ORDER BY f.path ASC, f.name ASC
            """, (workspace_id,))
            folders = [dict(r) for r in cur.fetchall()]

        for folder in folders:
            prefix = (folder.get("path") or "") + "/"
            recursive_total = int(folder.get("direct_documents_count") or 0)
            for other in folders:
                if other["id"] != folder["id"] and (other.get("path") or "").startswith(prefix):
                    recursive_total += int(other.get("direct_documents_count") or 0)
            folder["documents_count"] = recursive_total

        return folders

    @classmethod
    def create_folder(cls, workspace_id: str, name: str, parent_id: Optional[str] = None) -> Dict[str, Any]:
        """Create a folder at root or nested under parent_id."""
        clean_name = name.strip()
        if not clean_name or "/" in clean_name or "\\" in clean_name:
            raise FolderError("Tên thư mục không hợp lệ hoặc chứa ký tự đặc biệt.")

        with get_db_cursor(commit=True) as cur:
            # Check for sibling duplicate name
            cur.execute("""
                SELECT id FROM folders 
                WHERE workspace_id = ? AND (parent_id IS ? OR parent_id = ?) AND name = ? AND deleted_at IS NULL
            """, (workspace_id, parent_id, parent_id, clean_name))
            if cur.fetchone():
                raise FolderError(f"Thư mục '{clean_name}' đã tồn tại ở cấp này.")

            # Compute parent path
            parent_path = ""
            if parent_id:
                cur.execute("SELECT path FROM folders WHERE id = ? AND workspace_id = ? AND deleted_at IS NULL", 
                            (parent_id, workspace_id))
                parent_row = cur.fetchone()
                if not parent_row:
                    raise FolderError("Thư mục cha không tồn tại hoặc đã bị xóa.")
                parent_path = parent_row["path"]

            folder_id = f"fld_{uuid.uuid4().hex[:10]}"
            path = f"{parent_path}/{clean_name}"

            cur.execute("""
                INSERT INTO folders (id, workspace_id, parent_id, name, path, type, icon)
                VALUES (?, ?, ?, ?, ?, 'custom', 'folder')
            """, (folder_id, workspace_id, parent_id, clean_name, path))

            return {"id": folder_id, "name": clean_name, "parent_id": parent_id, "path": path}

    @classmethod
    def move_folder(cls, workspace_id: str, folder_id: str, new_parent_id: Optional[str]) -> Dict[str, Any]:
        """Moves folder to new_parent_id with Cycle Prevention."""
        if folder_id == new_parent_id:
            raise FolderError("Không thể di chuyển thư mục vào chính nó.")

        with get_db_cursor(commit=True) as cur:
            cur.execute("SELECT id, name, path FROM folders WHERE id = ? AND workspace_id = ?", (folder_id, workspace_id))
            folder = cur.fetchone()
            if not folder:
                raise FolderError("Thư mục không tồn tại.")

            # Cycle prevention: new_parent cannot be a descendant of folder
            if new_parent_id:
                cur.execute("SELECT id, path FROM folders WHERE id = ? AND workspace_id = ?", (new_parent_id, workspace_id))
                new_parent = cur.fetchone()
                if not new_parent:
                    raise FolderError("Thư mục đích không tồn tại.")
                if new_parent["path"].startswith(folder["path"] + "/"):
                    raise FolderError("Phát hiện chu trình: Không thể di chuyển thư mục cha vào trong thư mục con của chính nó!")

            # Check duplicate name at target
            cur.execute("""
                SELECT id FROM folders 
                WHERE workspace_id = ? AND (parent_id IS ? OR parent_id = ?) AND name = ? AND id != ? AND deleted_at IS NULL
            """, (workspace_id, new_parent_id, new_parent_id, folder["name"], folder_id))
            if cur.fetchone():
                raise FolderError(f"Tại thư mục đích đã tồn tại thư mục có tên '{folder['name']}'.")

            # Update path and descendants paths
            old_path = folder["path"]
            new_base = new_parent["path"] if new_parent_id else ""
            new_path = f"{new_base}/{folder['name']}"

            cur.execute("UPDATE folders SET parent_id = ?, path = ? WHERE id = ?", (new_parent_id, new_path, folder_id))
            
            # Update all descendants paths
            cur.execute("""
                UPDATE folders 
                SET path = ? || substr(path, length(?) + 1)
                WHERE workspace_id = ? AND path LIKE ? || '/%'
            """, (new_path, old_path, workspace_id, old_path))

            return {"id": folder_id, "new_parent_id": new_parent_id, "new_path": new_path}

    @classmethod
    def soft_delete_folder(cls, workspace_id: str, folder_id: str) -> bool:
        """Soft delete folder and its contents (recoverable trash)."""
        now = datetime.utcnow().isoformat()
        with get_db_cursor(commit=True) as cur:
            cur.execute("SELECT path FROM folders WHERE id = ? AND workspace_id = ?", (folder_id, workspace_id))
            f = cur.fetchone()
            if not f:
                raise FolderError("Thư mục không tồn tại.")

            # Soft delete folder & descendants
            cur.execute("""
                UPDATE folders SET deleted_at = ?
                WHERE workspace_id = ? AND (id = ? OR path LIKE ? || '/%')
            """, (now, workspace_id, folder_id, f["path"]))

            # Soft delete contained documents
            cur.execute("""
                UPDATE documents SET deleted_at = ?
                WHERE workspace_id = ? AND folder_id IN (
                    SELECT id FROM folders WHERE workspace_id = ? AND (id = ? OR path LIKE ? || '/%')
                )
            """, (now, workspace_id, workspace_id, folder_id, f["path"]))

            return True

    @classmethod
    def restore_folder(cls, workspace_id: str, folder_id: str) -> bool:
        """Restores a soft-deleted folder and its contents."""
        with get_db_cursor(commit=True) as cur:
            cur.execute("SELECT path FROM folders WHERE id = ? AND workspace_id = ?", (folder_id, workspace_id))
            f = cur.fetchone()
            if not f:
                raise FolderError("Thư mục không tồn tại.")

            cur.execute("""
                UPDATE folders SET deleted_at = NULL
                WHERE workspace_id = ? AND (id = ? OR path LIKE ? || '/%')
            """, (workspace_id, folder_id, f["path"]))

            cur.execute("""
                UPDATE documents SET deleted_at = NULL
                WHERE workspace_id = ? AND folder_id IN (
                    SELECT id FROM folders WHERE workspace_id = ? AND (id = ? OR path LIKE ? || '/%')
                )
            """, (workspace_id, workspace_id, folder_id, f["path"]))

            return True
