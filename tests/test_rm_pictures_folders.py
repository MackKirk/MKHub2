"""R&M Pictures default folders, legacy remap, and cleanup helpers."""
from __future__ import annotations

import unittest
import uuid
from unittest.mock import MagicMock, patch

from app.models.models import FormTemplate, Project, ProjectFolder
from app.services import rm_pictures_folders as rmp


class RemapAndDefaultsTests(unittest.TestCase):
    def test_default_folders_only_invoice_and_proposal(self):
        names = [n for n, _ in rmp.RM_PICTURES_DEFAULT_FOLDERS]
        self.assertEqual(names, ["Invoice Photos", "Proposal Photos"])

    def test_remap_legacy_names(self):
        self.assertEqual(
            rmp.remap_legacy_pictures_folder_name("Unused Extra Invoicing Photos"),
            "Invoice Photos",
        )
        self.assertEqual(
            rmp.remap_legacy_pictures_folder_name("Unused Extra Proposal Photos"),
            "Proposal Photos",
        )
        self.assertEqual(
            rmp.remap_legacy_pictures_folder_name("Photos for Additional Recommendations"),
            "Proposal Photos",
        )
        self.assertEqual(
            rmp.remap_legacy_pictures_folder_name("Invoice Photos"),
            "Invoice Photos",
        )


class CleanupHelpersTests(unittest.TestCase):
    @patch.object(rmp, "_folder_is_empty")
    def test_cleanup_dry_run_counts_without_deleting(self, mock_empty):
        db = MagicMock()
        tpl = MagicMock()
        tpl.id = uuid.uuid4()
        tpl.definition = {
            "fieldwork_settings": {
                "default_pictures_folder": "Unused Extra Proposal Photos",
            }
        }
        project_row = MagicMock()
        project_row.id = uuid.uuid4()

        folder_empty = MagicMock()
        folder_empty.id = uuid.uuid4()
        folder_empty.project_id = project_row.id
        folder_empty.name = "Unused Extra Invoicing Photos"

        folder_full = MagicMock()
        folder_full.id = uuid.uuid4()
        folder_full.project_id = project_row.id
        folder_full.name = "Unused Extra Proposal Photos"

        mock_empty.side_effect = lambda _db, folder: folder is folder_empty

        def query_side_effect(*args):
            q = MagicMock()
            target = args[0]
            if target is FormTemplate:
                q.all.return_value = [tpl]
                return q
            if target is Project.id:
                filt = MagicMock()
                filt.all.return_value = [project_row]
                q.filter.return_value = filt
                return q
            if target is ProjectFolder:
                filt = MagicMock()
                filt.all.return_value = [folder_empty, folder_full]
                q.filter.return_value = filt
                return q
            return q

        db.query.side_effect = query_side_effect

        summary = rmp.cleanup_rm_legacy_pictures_folders(db, apply=False)

        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["templates_remapped"], 1)
        self.assertEqual(summary["folders_deleted"], 1)
        self.assertEqual(summary["folders_skipped_nonempty"], 1)
        db.delete.assert_not_called()
        db.commit.assert_not_called()
        self.assertEqual(
            tpl.definition["fieldwork_settings"]["default_pictures_folder"],
            "Unused Extra Proposal Photos",
        )

    @patch.object(rmp, "_folder_is_empty")
    def test_cleanup_apply_remaps_and_deletes_empty(self, mock_empty):
        db = MagicMock()
        tpl = MagicMock()
        tpl.id = uuid.uuid4()
        tpl.definition = {
            "fieldwork_settings": {
                "default_pictures_folder": "Photos for Additional Recommendations",
            }
        }
        project_row = MagicMock()
        project_row.id = uuid.uuid4()

        folder_empty = MagicMock()
        folder_empty.id = uuid.uuid4()
        folder_empty.project_id = project_row.id
        folder_empty.name = "Unused Extra Invoicing Photos"

        mock_empty.return_value = True

        def query_side_effect(*args):
            q = MagicMock()
            target = args[0]
            if target is FormTemplate:
                q.all.return_value = [tpl]
                return q
            if target is Project.id:
                filt = MagicMock()
                filt.all.return_value = [project_row]
                q.filter.return_value = filt
                return q
            if target is ProjectFolder:
                filt = MagicMock()
                filt.all.return_value = [folder_empty]
                q.filter.return_value = filt
                return q
            return q

        db.query.side_effect = query_side_effect

        summary = rmp.cleanup_rm_legacy_pictures_folders(db, apply=True)

        self.assertFalse(summary["dry_run"])
        self.assertEqual(summary["templates_remapped"], 1)
        self.assertEqual(summary["folders_deleted"], 1)
        self.assertEqual(
            tpl.definition["fieldwork_settings"]["default_pictures_folder"],
            "Proposal Photos",
        )
        db.delete.assert_called_once_with(folder_empty)
        db.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
