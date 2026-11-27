"""Native F5A scope tests. All archives, images and copies are private fixtures."""
import copy
import csv
import gc
import hashlib
import json
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import bundle, image
from alpr_eval_sorter import local_training as local
from alpr_eval_sorter.packages import inventory_complete, sha256_file
from alpr_eval_sorter.session import SortingSession


@pytest.fixture
def native_f5a(tmp_path, monkeypatch):
    root = tmp_path / "start4"
    profile = copy.deepcopy(local.PROFILE)
    profile["id"] = "F5A_SYNTHETIC_TEST_ONLY"
    paths = {key: root / ref[0] for key, ref in profile["refs"].items()}
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    for key in ("mp_checkpoint", "plate_checkpoint", "character_checkpoint", "plate_parent_checkpoint", "character_parent_checkpoint"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
        paths[key].write_bytes(("synthetic weights " + key).encode())
    ck = {key: sha256_file(path) for key, path in paths.items() if key.endswith("checkpoint")}
    source = tmp_path / "candidates"
    known = image(source / "0_known.png", "red")
    image(source / "1_new.png", "blue")
    image(source / "2_unlabeled.png", "white")
    mt_only = image(tmp_path / "references/mt.png", "yellow")
    mz_only = image(tmp_path / "references/mz.png", "green")
    def inventory(role, ds, hashes):
        return {"schema": "alpr.training_source_hashes.v1", "role": role, "dataset_id": ds,
                "status": "complete", "sample_count": len(hashes), "unresolved_source_count": 0,
                "unresolved_dataset_count": 0, "enumeration_error_count": 0,
                "source_scene_hashes": [{"sha256": h, "splits": ["test", "train", "val"]} for h in sorted(hashes)],
                "artifact_hashes": [{"sha256": h, "split": "train", "kind": "image" if role == "plate" else "crop"} for h in sorted(hashes)]}
    own = {"plate": inventory("plate", local.MODELS["plate"][2], {sha256_file(known), sha256_file(mt_only)}),
           "character": inventory("character", local.MODELS["character"][2], {sha256_file(known), sha256_file(mz_only)})}
    def model(role, identity, checkpoint, tr, inv=None):
        p = tmp_path / (identity + ".alprmodel")
        manifest = {"schema": "alpr.model.v1", "model_id": identity, "role": role,
                    "source": {"checkpoint_sha256": checkpoint}, "training": tr}
        data = {}
        if role == "vehicle":
            data = {"variants/ncnn/model.param": b"synthetic param", "variants/ncnn/model.bin": b"synthetic bin"}
            manifest["variants"] = [{"id": "ncnn-fp32", "runtime": "ncnn", "precision": "fp32", "files": list(data),
                                     "sha256": {n: hashlib.sha256(v).hexdigest() for n, v in data.items()}}]
        if inv:
            raw = copy.deepcopy(inv)
            if identity in {v[0] for v in local.MODELS.values()}:
                raw.update(status="partial", unresolved_dataset_count=1)
            data["training_source_hashes.json"] = json.dumps(raw).encode()
            manifest["training_source_inventory"] = {"schema": raw["schema"], "file": "training_source_hashes.json",
                "sha256": hashlib.sha256(data["training_source_hashes.json"]).hexdigest(),
                "source_scene_hash_count": len(raw["source_scene_hashes"]), "artifact_hash_count": len(raw["artifact_hashes"])}
        with zipfile.ZipFile(p, "w") as z:
            for name, content in data.items(): z.writestr(name, content)
            z.writestr("manifest.json", json.dumps(manifest))
        return p
    children, parent_models, histories = {}, {}, {"plate": {}, "character": {}}
    for role, (identity, run_id, ds) in local.MODELS.items():
        parent_id, parent_run, parent_ds = local.PARENTS[role]
        tr = {"dataset_id": ds, "run_id": run_id, "parent_run_id": parent_run,
              "lineage": [{"run_id": parent_run, "dataset_id": parent_ds,
                           "output_checkpoint_sha256": ck[role + "_parent_checkpoint"]}]}
        children[role] = model(role, identity, ck[role + "_checkpoint"], tr, own[role])
        parent_inv = copy.deepcopy(own[role]); parent_inv["dataset_id"] = parent_ds
        parent_models[role] = model(role, parent_id, ck[role + "_parent_checkpoint"], {"dataset_id": parent_ds}, parent_inv if role == "character" else None)
        histories[role][run_id] = {"parent_run_id": parent_run,
            "input_checkpoint_snapshot": {"sha256": ck[role + "_parent_checkpoint"]},
            "output_checkpoint_snapshot": {"best_checkpoint_sha256": ck[role + "_checkpoint"]},
            "training_dataset_snapshot": {"dataset_id": ds, "training_source_hash_inventory": own[role]}}
        histories[role][parent_run] = {"training_dataset_snapshot": {"dataset_id": parent_ds},
            "output_checkpoint_snapshot": {"best_checkpoint_sha256": ck[role + "_parent_checkpoint"]}}
    mp = model("vehicle", "vehicle-yolo26n", ck["mp_checkpoint"], {"provenance_status": "legacy_unknown"})
    legacy_char = model("character", "transport_only", ck["character_parent_checkpoint"], {})
    paths["day"].parent.mkdir(parents=True, exist_ok=True)
    paths["mp"].parent.mkdir(parents=True, exist_ok=True)
    paths["mz_parent"].parent.mkdir(parents=True, exist_ok=True)
    bundle(paths["day"], list(children.values()))
    bundle(paths["mp"], [mp, parent_models["plate"], legacy_char])
    paths["mz_parent"].write_bytes(parent_models["character"].read_bytes())
    write(paths["mt_history"], {"runs": histories["plate"]})
    write(paths["mz_history"], {"runs": histories["character"]})
    write(paths["mp_metadata"], {"extra": {"source": {"kind": "ultralytics_catalog", "model_key": "yolo26n", "asset_name": "yolo26n.pt"}}})
    for key in ("parent_log", "parent_audit"):
        write(paths[key], {"synthetic": key})
    profile.update(parent_split=local.digest("effective"), parent_input_split=local.digest("input"), alias_count=0)
    parent_run = copy.deepcopy(histories["plate"][local.PARENTS["plate"][1]])
    parent_run["training_dataset_snapshot"]["split_sha256"] = profile["parent_split"]
    parent_run["training_dataset_input_snapshot"] = {"split_sha256": profile["parent_input_split"]}
    parent_run["dataset_preparation"] = {"status": "verified_historical_jpeg_repair", "worker_log_sha256": sha256_file(paths["parent_log"]), "changed_files": []}
    write(paths["parent_history"], {"runs": {local.PARENTS["plate"][1]: parent_run}})
    sets = [{x["sha256"] for x in own[r]["source_scene_hashes"]} for r in ("plate", "character")]
    profile.update(counts={"plate": 2, "character": 2, "shared": 1, "union": 3},
        union_sha256=local.digest(sorted(sets[0] | sets[1])), parent_rows_sha256=local.digest(own["plate"]["source_scene_hashes"]))
    profile["refs"] = {key: (str(path.relative_to(root)), sha256_file(path)) for key, path in paths.items()}
    monkeypatch.setattr(local, "PROFILE", profile)
    packages, scope = local.load_f5a_scope(paths["day"])
    return source, packages, scope, paths


def test_external_mp_and_recovered_local_parents(native_f5a):
    _, packages, scope, _ = native_f5a
    assert not inventory_complete(packages)
    assert scope["external_mp"]["classification"] == "externally_pretrained/no_local_training"
    assert "source_scene_hashes" not in scope["external_mp"]
    assert scope["counts"] == {"plate": 2, "character": 2, "shared": 1, "union": 3}
    assert local.scope_status(packages, ["train", "val", "test"], scope)["ok"]


def test_native_scan_label_copy_and_resume_without_extra_review(tmp_path, native_f5a):
    source, packages, scope, _ = native_f5a
    s = SortingSession.scan(source, tmp_path / "out", packages, buckets=["DAY"], local_training_scope=scope)
    try:
        assert s.state["records"][0]["decision"] == "excluded_model_overlap"
        assert not s.state["inventory_complete"] and not s.state["independence"]["ok"]
        s.assign("DAY")
        assert s.copy_labeled()["copied"] == 1
        audit = json.loads((s.output / "sorting_manifest.json").read_bytes())
        assert audit["schema"] == "alpr.eval_sorting_manifest.v2"
        assert not audit["inventory_complete"] and not audit["local_reviews"]
        assert audit["local_training_scope"]["full_independence"] == "NOT_ASSESSED"
        row = next(r for r in audit["records"] if r["decision"] == "labeled")
        assert row["scene_classification_basis"] == "OPERATOR_BUCKET_LABEL"
        assert row["visual_similarity_status"] == "NOT_ASSESSED" and row["local_reviewed"] is False
        assert row["local_review_note"] == "" and row["local_training_claim"] == local.EXACT_CLAIM
        assert row["external_pretraining_limit"] == local.LIMITATION
        assert audit["local_training_status"]["similarity"] == "NOT_ASSESSED"
        assert all(e["action"] != "local_source_review" for e in audit["events"])
        with (s.output / "sorting_manifest.csv").open(encoding="utf-8-sig", newline="") as stream:
            exported = next(r for r in csv.DictReader(stream) if r["decision"] == "labeled")
        assert exported["visual_similarity_status"] == "NOT_ASSESSED"
        assert exported["local_reviewed"] == "False" and exported["local_review_note"] == ""
    finally: s.close()
    s = SortingSession.resume(tmp_path / "out")
    try:
        assert s.state["schema"] == "alpr.eval_sorting_session.v2"
        assert "local_review_pending" not in s.counts()
        assert s.copy_labeled()["unchanged"] == 1
        s.clear_label()
        assert s.copy_labeled()["removed"] == 1
        assert s.counts()["copied"] == 0
    finally: s.close()


@pytest.mark.parametrize("case", ["unknown_origin", "local_run", "wrong_sha", "missing_variant"])
def test_external_mp_invalid_origin_is_stop(native_f5a, case):
    _, packages, scope, paths = native_f5a
    m = local._manifest(packages[1], "vehicle"); meta = json.loads(paths["mp_metadata"].read_bytes())
    sha = scope["external_mp"]["checkpoint_sha256"]
    if case == "unknown_origin": meta["extra"]["source"]["kind"] = "unknown"
    if case == "local_run": m["training"]["run_id"] = "local-finetune"
    if case == "wrong_sha": sha = "f" * 64
    if case == "missing_variant": m["variants"] = []
    with pytest.raises(ValueError): local.verify_external_mp(m, meta, sha)


@pytest.mark.parametrize("case", ["missing_parent", "crop_instead_of_scene", "changed_history", "changed_package"])
def test_changed_native_proof_is_stop(native_f5a, case):
    _, packages, scope, paths = native_f5a
    key = {"missing_parent": "parent_history", "crop_instead_of_scene": "mt_history",
           "changed_history": "mz_history", "changed_package": "mp"}[case]
    if case == "missing_parent": paths[key].unlink()
    elif case == "crop_instead_of_scene":
        data = json.loads(paths[key].read_bytes())
        inv = data["runs"][local.MODELS["plate"][1]]["training_dataset_snapshot"]["training_source_hash_inventory"]
        inv["source_scene_hashes"] = inv["artifact_hashes"]
        paths[key].write_text(json.dumps(data), encoding="utf-8")
    else: paths[key].write_bytes(b"changed synthetic proof")
    with pytest.raises(ValueError): local.verify_scope_sources(packages, ["train", "val", "test"], scope)


@pytest.mark.parametrize("case", ["split", "scope", "image", "model_id", "overlap", "unknown_decision", "exact_not_checked"])
def test_native_copy_rechecks_source_and_scope(tmp_path, native_f5a, case):
    source, packages, scope, _ = native_f5a
    s = SortingSession.scan(source, tmp_path / "out", packages, buckets=["DAY"], local_training_scope=scope)
    try:
        s.assign("DAY")
        if case == "split": s.state["split_filter"] = ["train"]
        if case == "scope": s.state["local_training_scope"]["counts"]["union"] += 1
        if case == "image": Path(s.current["source_path"]).write_bytes(b"changed image")
        if case == "model_id": s.state["packages"][0]["models"][0]["model_id"] = "different"
        if case == "overlap": s.state["records"][s.current_index]["candidate_sha256"] = next(iter(local.local_index(scope)))
        if case == "unknown_decision": s.state["records"][s.current_index]["decision"] = "unknown"
        if case == "exact_not_checked": s.state["local_training_status"]["exact_overlap"] = "NOT_CHECKED"
        with pytest.raises(ValueError): s.copy_labeled()
        assert not (s.output / "DAY").exists()
    finally: s.close()


def test_final_test_path_is_rejected_before_scan(tmp_path, native_f5a):
    _, packages, scope, _ = native_f5a
    protected = tmp_path / "final_test"; protected.mkdir()
    with pytest.raises(ValueError, match="final_test"):
        SortingSession.scan(protected, tmp_path / "out", packages, local_training_scope=scope)
    assert not (tmp_path / "out").exists()


def test_known_aliases_must_belong_to_verified_scene_union(native_f5a):
    _, _, scope, paths = native_f5a
    data = json.loads(paths["parent_history"].read_bytes())
    prep = data["runs"][local.PARENTS["plate"][1]]["dataset_preparation"]
    hashes = sorted(local.local_index(scope))
    prep["changed_files"] = [{"file": "synthetic_repair.jpg", "original_sha256": hashes[0], "current_sha256": hashes[1]}]
    paths["parent_history"].write_text(json.dumps(data), encoding="utf-8")
    local.PROFILE["alias_count"] = 1
    local.PROFILE["refs"]["parent_history"] = (local.PROFILE["refs"]["parent_history"][0], sha256_file(paths["parent_history"]))
    _, checked = local.load_f5a_scope(paths["day"])
    assert len(checked["known_aliases"]) == 1 and all(h in local.local_index(checked) for h in hashes)
    prep["changed_files"][0]["original_sha256"] = "e" * 64
    paths["parent_history"].write_text(json.dumps(data), encoding="utf-8")
    local.PROFILE["refs"]["parent_history"] = (local.PROFILE["refs"]["parent_history"][0], sha256_file(paths["parent_history"]))
    with pytest.raises(ValueError, match="JPEG"): local.load_f5a_scope(paths["day"])


def test_native_gui_loads_profile_and_uses_existing_copy(tmp_path, native_f5a, monkeypatch):
    import tkinter as tk
    from alpr_eval_sorter.ui import SorterApp
    source, _, _, paths = native_f5a
    root = tk.Tk(); app = SorterApp(root)
    def settle():
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if app._closed: return
            root.update()
            ready = not app.session or not app.session.pool or app.displayed_index == app.session.current_index
            if not app.busy and app.messages.empty() and ready: return
            time.sleep(.02)
        raise AssertionError(app.status_var.get())
    monkeypatch.setattr("alpr_eval_sorter.ui.filedialog.askopenfilename", lambda **_: str(paths["day"]))
    try:
        app.choose_f5a_scope(); settle()
        assert app.local_training_scope and "NOT_CHECKED" in app.warning_var.get()
        mp_rows = [app.package_table.item(i, "values") for i in app.package_table.get_children()
                   if app.package_table.item(i, "values")[2] == "vehicle-yolo26n"]
        assert mp_rows[0][5] == "—" and "Zewnętrzny" in mp_rows[0][6]
        app.source_var.set(str(source)); app.output_var.set(str(tmp_path / "out"))
        app.scan(); settle()
        assert app.session and "CHECKED" in app.warning_var.get()
        app.assign("DAY")
        assert app.copy_button.instate(["!disabled"])
        for size in ("900x650", "1180x830"):
            root.geometry(size); root.update()
            assert app.copy_button.winfo_rooty() + app.copy_button.winfo_height() < app.progress.winfo_rooty()
            assert not hasattr(app, "review_frame")
        app.copy_button.invoke(); settle()
        assert app.session.counts()["copied"] == 1
    finally:
        app.close(); settle()
        del app, root
        gc.collect()  # collect Tk variables on their owning thread


@pytest.fixture
def old_forty_draft(tmp_path, native_f5a):
    """Private F5A/04-shaped v2 draft; never opens the operator's photographs."""
    _, packages, scope, _ = native_f5a
    source, output = tmp_path / "forty", tmp_path / "forty_out"
    buckets = [f"{time_of_day}_{count}" for time_of_day in ("DAY", "NIGHT") for count in ("0", "1", "2", "3_PLUS")]
    for i in range(40): image(source / f"scene_{i:02}.png", (i + 1, 40, 100))
    s = SortingSession.scan(source, output, packages, buckets=buckets, local_training_scope=scope)
    try:
        for i in range(40):
            s.go_to(i); s.assign(buckets[i % 8])
    finally: s.close()
    state_path, draft_path = output / "sorting_session.json", output / "sorting_draft.json"
    state = json.loads(state_path.read_bytes())
    state["local_training_status"]["similarity"] = "OPERATOR_REVIEW_REQUIRED"
    raw = json.dumps(state, ensure_ascii=False).encode("utf-8")
    state_path.write_bytes(raw)
    draft = json.loads(draft_path.read_bytes())
    draft["session_sha256"] = hashlib.sha256(raw).hexdigest()
    draft["counts"]["local_review_pending"] = 40
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    return output, draft, raw


@pytest.mark.parametrize("optional_reviews", ["empty", "absent"])
def test_old_v2_forty_labels_resume_unchanged_without_confirmation(old_forty_draft, optional_reviews):
    output, before, raw = old_forty_draft
    if optional_reviews == "absent":
        before.pop("local_reviews")
        (output / "sorting_draft.json").write_text(json.dumps(before), encoding="utf-8")
    s = SortingSession.resume(output)
    try:
        for key in ("labels", "cursor", "history", "events", "label_times", "revision", "buckets", "session_sha256"):
            assert s.draft[key] == before[key]
        assert (output / "sorting_session.json").read_bytes() == raw
        assert s.state["local_training_scope"]["sha256"] == local.digest(
            {k: v for k, v in s.state["local_training_scope"].items() if k != "sha256"})
        assert s.state["local_training_status"]["similarity"] == "NOT_ASSESSED"
        assert s.counts()["labeled"] == 40 and s.counts()["unlabeled"] == 0
        assert "local_review_pending" not in s.counts()
        assert s.copy_labeled()["copied"] == 40
        audit = json.loads((output / "sorting_manifest.json").read_bytes())
        assert not audit["local_reviews"]
        assert len([r for r in audit["records"] if r["decision"] == "labeled"]) == 40
        assert all(r["visual_similarity_status"] == "NOT_ASSESSED" for r in audit["records"])
        assert all("visual_similarity_verified" not in r for r in audit["records"])
    finally: s.close()


def test_real_legacy_optional_reviews_are_preserved_but_not_required(tmp_path, native_f5a):
    source, packages, scope, _ = native_f5a
    s = SortingSession.scan(source, tmp_path / "out", packages, buckets=["DAY", "NIGHT"], local_training_scope=scope)
    try:
        s.assign("DAY"); s.set_local_review("Actual legacy note for the synthetic blue scene", True)
        s.navigate(1); s.assign("NIGHT"); s.set_local_review("Unconfirmed legacy note", False)
        reviews, events = copy.deepcopy(s.draft["local_reviews"]), copy.deepcopy(s.draft["events"])
    finally: s.close()
    s = SortingSession.resume(tmp_path / "out")
    try:
        assert s.draft["local_reviews"] == reviews and s.draft["events"] == events
        assert s.copy_labeled()["copied"] == 2
        audit = json.loads((s.output / "sorting_manifest.json").read_bytes())
        assert audit["local_reviews"] == reviews
        assert [r["local_reviewed"] for r in audit["records"] if r["decision"] == "labeled"] == [True, False]
        assert [r["local_review_note"] for r in audit["records"] if r["decision"] == "labeled"] == [r["note"] for r in reviews.values()]
        assert s.draft["events"][:len(events)] == events
        with (s.output / "sorting_manifest.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = [r for r in csv.DictReader(stream) if r["decision"] == "labeled"]
        assert [r["local_reviewed"] for r in rows] == ["True", "False"]
        assert all(r["visual_similarity_status"] != "PASS" for r in rows)
    finally: s.close()


@pytest.mark.parametrize("decision", ["excluded_model_overlap", "duplicate_candidate", "unreadable"])
def test_excluded_candidates_cannot_receive_a_copy_via_draft(tmp_path, native_f5a, decision):
    source, packages, scope, _ = native_f5a
    (source / "3_duplicate.png").write_bytes((source / "1_new.png").read_bytes())
    (source / "4_bad.jpg").write_bytes(b"not an image")
    s = SortingSession.scan(source, tmp_path / "out", packages, buckets=["DAY"], local_training_scope=scope)
    try:
        assert len(s.pool) == 2
        assert all(s.counts()[k] == 1 for k in ("excluded_model_overlap", "duplicate_candidate", "unreadable"))
        index = next(i for i, r in enumerate(s.state["records"]) if r["decision"] == decision)
        s.draft["labels"][str(index)] = "DAY"  # simulate a malformed saved selection
        with pytest.raises(ValueError, match="wykluczony"): s.copy_labeled()
        assert not (s.output / "DAY").exists()
        s.draft["labels"].clear()
    finally: s.close()


@pytest.mark.parametrize("boundary", ["final_source", "final_output", "desktop_source", "desktop_output", "nested_output"])
def test_b_protected_scan_boundaries_still_stop(tmp_path, native_f5a, boundary):
    source, packages, scope, paths = native_f5a
    output = tmp_path / "out"
    if boundary == "final_source": source = tmp_path / "FiNaL_TeSt"; source.mkdir()
    if boundary == "final_output": output = tmp_path / "final_test" / "out"
    if boundary == "desktop_source": source = paths["day"].parents[4]
    if boundary == "desktop_output": output = paths["day"].parents[4] / "candidate_out"
    if boundary == "nested_output": output = source / "out"
    with pytest.raises(ValueError):
        SortingSession.scan(source, output, packages, buckets=["DAY"], local_training_scope=scope)
    assert not output.exists()


def test_b_rechecks_boundary_and_proof_before_native_copy(tmp_path, native_f5a):
    source, packages, scope, paths = native_f5a
    s = SortingSession.scan(source, tmp_path / "out", packages, buckets=["DAY"], local_training_scope=scope)
    try:
        s.assign("DAY")
        s.state["output_dir"] = str(tmp_path / "final_test" / "out")
        with pytest.raises(ValueError, match="final_test"): s.copy_labeled()
        s.state["output_dir"] = str(s.output)
        paths["parent_history"].write_bytes(b"changed local parent proof")
        with pytest.raises(ValueError): s.copy_labeled()
        assert not (s.output / "DAY").exists()
    finally: s.close()


def test_native_tk_resumes_forty_labels_and_enables_original_cta(old_forty_draft, monkeypatch):
    import tkinter as tk
    from alpr_eval_sorter.ui import SorterApp
    from test_ui import drain
    output, before, raw = old_forty_draft
    def unexpected_modal(*args, **kwargs): pytest.fail("No additional confirmation is allowed")
    for method in ("askyesno", "showerror", "showwarning", "showinfo"):
        monkeypatch.setattr("alpr_eval_sorter.ui.messagebox." + method, unexpected_modal)
    monkeypatch.setattr("alpr_eval_sorter.ui.simpledialog.askstring", unexpected_modal)
    root = tk.Tk(); app = SorterApp(root)
    try:
        app.output_var.set(str(output)); app.resume(); drain(app)
        assert app.session.draft["labels"] == before["labels"]
        assert app.session.counts()["labeled"] == 40 and app.session.counts()["eligible"] == 40
        assert app.session.counts()["unlabeled"] == 0
        assert all(app.session.counts()[k] == 0 for k in ("excluded_model_overlap", "duplicate_candidate", "unreadable"))
        assert app.copy_button.cget("text") == "Wykonaj kopiowanie (40)"
        assert app.copy_button.instate(["!disabled"]) and not app.busy
        assert not any(hasattr(app, name) for name in ("review_frame", "review_note_entry", "review_check"))
        assert "Do oceny" not in app.stats_var.get() and "nieustalone" in app.warning_var.get()
        assert (output / "sorting_session.json").read_bytes() == raw
        assert not app.session.draft.get("local_reviews")
        for size in ("900x650", "1180x830"):
            root.geometry(size); root.update()
            assert app.canvas.winfo_height() > 100
            assert app.copy_button.winfo_rooty() + app.copy_button.winfo_height() < app.progress.winfo_rooty()
        # The existing shortcuts, wheel and undo still operate without dialogs.
        for key in "12345678":
            app.handle_key(SimpleNamespace(keysym=key, state=0, widget=app.canvas))
            assert app.session.current["bucket_name"] == app.buckets[int(key) - 1]
        for _ in range(8): app.undo()
        app.handle_key(SimpleNamespace(keysym="Left", state=0, widget=app.canvas)); drain(app)
        app.handle_wheel(SimpleNamespace(delta=-120, num=None)); drain(app)
        assert app.session.position == before["cursor"] and not app.busy
        assert app.session.draft["labels"] == before["labels"]
        app.copy_button.invoke(); drain(app)
        assert app.session.counts()["copied"] == 40
        assert not app.session.draft.get("local_reviews")
    finally:
        app.close(); drain(app)
        del app, root
        gc.collect()
