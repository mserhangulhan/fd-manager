from src.utils.config import ConfigManager
import customtkinter as ctk
from src.ui.settings_dialog import SettingsDialog

cfg = ConfigManager.get_instance()
print("general.language =", repr(cfg.get("general.language")))

for lang in ("Turkish", "English"):
    root = ctk.CTk()
    root.withdraw()
    root._lang = lang
    try:
        dlg = SettingsDialog(root, cfg)
        # Get tab names from internal structures
        names = list(getattr(dlg._tabs, "_name_to_tab_dict", {}).keys())
        if not names:
            names = list(getattr(dlg._tabs, "_tab_dict", {}).keys())
        print(f"{lang}: SettingsDialog OK, tabs:", names)
        dlg.destroy()
    except Exception as e:
        print(f"{lang}: SettingsDialog FAILED:", type(e).__name__, e)
    root.destroy()

# Test statusbar translations
from src.ui.main_window import MainWindow
from src.utils.i18n import tr
print("\nready EN:", tr("ready", "English"))
print("ready TR:", tr("ready", "Turkish"))
print("about_tab EN:", tr("about_tab", "English"))
print("about_tab TR:", tr("about_tab", "Turkish"))
print("All checks done.")