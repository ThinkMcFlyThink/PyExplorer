"""
Sync - keeping two or more folders the same (Tools -> Synchronise folders..., ui/sync/). No Qt.

    model.py       what is synchronised and how (SyncSetup), and the saved ones
    memory.py      what the folders held after the last sync: what was deleted since, what was changed
    compare.py     reads the folders, and works out what is to be done about every file
    work.py        hands that to the copy engine (services/transfer_engine.py), and notes down what was done

    sides = [Side(vfs.resolve(f), f) for f in setup.folders]
    found = read(setup, sides, memories, token, report)
    work = Work(found, OldVersions(vfs, setup.old, setup.old_folder, engine.copy_to), memories)
    engine.start_plan("sync", setup.title, setup.folders, work.plan)

Nothing is changed before that last line. Reading the folders side by side (services/lineup.py) is
shared with merging copies in Duplicates; copying, checking, replacing and the trash with every other
copy the app makes.
"""
