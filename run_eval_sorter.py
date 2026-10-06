if __name__ == "__main__":
    try:
        from alpr_eval_sorter.ui import main
        main()
    except Exception as exc:
        import tempfile
        import traceback
        from pathlib import Path
        import tkinter as tk
        from tkinter import messagebox

        log = Path(tempfile.gettempdir()) / "alpr_eval_sorter_startup.log"
        with log.open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Nie udało się uruchomić sortowni",
                             f"{exc}\n\nSprawdź instalację zależności z requirements.txt.\nLog: {log}", parent=root)
        root.destroy()
