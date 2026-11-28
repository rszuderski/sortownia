"""External image lists; all writes/copies use private synthetic fixtures."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tkinter as tk

import pytest
from conftest import image, model_package, experiment_contract
from alpr_eval_sorter import exclusions
from alpr_eval_sorter.packages import read_package, sha256_file
from alpr_eval_sorter.session import SortingSession


def write_list(path, hashes):
    path.write_text("\n".join(hashes) + "\n", encoding="utf-8")
    return exclusions.read_list(path)


def test_real_f5a_manifest_read_only_private_copy(tmp_path):
    original = Path(r"C:\Users\48572\Desktop\ALPR_EKSPERYMENTY\F5A-ROI-A12-01\01_materialy\02_MATERIAL_ZATWIERDZONY\sorting_manifest.json")
    if not original.is_file():
        pytest.skip("Local F5A manifest unavailable")
    before = original.read_bytes()
    path = tmp_path / "F5A.json"
    path.write_bytes(before)  # metadata only; no production photo is copied
    source = exclusions.read_list(path)
    data = json.loads(before)
    expected = {r["candidate_sha256"] for r in data["records"] if r["export_status"] == "copied"}
    assert source["row_count"] == source["image_count"] == len(expected) == 40
    assert set(source["hashes"]) == expected
    assert source["file_sha256"] == hashlib.sha256(before).hexdigest()
    assert source["file_sha256"] not in source["hashes"]
    assert original.read_bytes() == before


@pytest.mark.parametrize("suffix,text", [
    (".txt", "# fotografie\n" + "a"*64 + "\n" + "B"*64 + "\n" + "a"*64),
    (".csv", "sha256\n" + "a"*64 + "\n" + "B"*64 + "\n" + "a"*64),
    (".csv", "source_image_id;manifest_sha256\nimg-sha256-" + "a"*64 + ";" + "f"*64 + "\nimg-sha256-" + "b"*64 + ";" + "e"*64),
    (".json", json.dumps(["a"*64, "B"*64, "a"*64])),
    (".json", json.dumps({"images": [{"image_sha256": "a"*64}, {"source_image_id": "img-sha256-"+"b"*64}]})),
    (".json", json.dumps({"schema": "alpr.training_source_hashes.v1", "source_scene_hashes": [{"sha256": "a"*64}, {"sha256": "b"*64}],
                          "artifact_hashes": [{"sha256": "f"*64, "kind": "crop"}]})),
    (".json", json.dumps({"schema": "alpr.f5a.a2.mapping.v1", "exposures": [{"photo_sha256": "a"*64, "archive_sha256": "f"*64},
                          {"photo_sha256": "b"*64, "archive_sha256": "e"*64}, {"photo_sha256": "a"*64}]})),
    (".json", json.dumps({"schema": "alpr.photo_reference.v3", "images": {
        "one":{"source_file_sha256":"a"*64,"image_id":"img-sha256-"+"a"*64},
        "two":{"source_file_sha256":"b"*64,"image_id":"img-sha256-"+"b"*64}}})),
])
def test_formats_and_only_image_hashes(tmp_path, suffix, text):
    p=tmp_path/("list"+suffix);p.write_text(text,encoding="utf-8-sig")
    source=exclusions.read_list(p)
    assert source["hashes"]==["a"*64,"b"*64] and source["image_count"]==2
    assert source["file_sha256"]==sha256_file(p)


def test_sorter_manifest_only_exported_images_and_multiple_lists(tmp_path):
    p=tmp_path/"list.json"
    p.write_text(json.dumps({"schema":"alpr.eval_sorting_manifest.v2", "sha256":"f"*64,
        "records":[{"candidate_sha256":"a"*64,"export_status":"copied","output_path":"private/a.png"},
                   {"candidate_sha256":"b"*64,"export_status":"not_copied","output_path":""},
                   {"candidate_sha256":"c"*64,"export_status":"outdated","output_path":"private/c.png"}]}))
    a=exclusions.read_list(p);b=write_list(tmp_path/"more.txt",["a"*64,"d"*64])
    assert set(exclusions.index([a,b]))=={"a"*64,"c"*64,"d"*64}
    assert len(exclusions.index([a,b])["a"*64])==2


@pytest.mark.parametrize("suffix,value", [
    (".txt","abc"),(".txt","a"*64+"\n"+"g"*64),(".txt",""),(".json",json.dumps("a"*64)),
    (".json",json.dumps({"sha256":"a"*64})),
    (".json",json.dumps({"schema":"alpr.model.v1","sha256":"a"*64,"images":["b"*64]})),
    (".json",json.dumps({"schema":"unknown","photos":["a"*64]})),
    (".json",json.dumps([{"sha256":"a"*64,"model_id":"MZ"}])),
    (".json",json.dumps([{"sha256":"a"*64,"kind":"crop"}])),
    (".json",json.dumps([{"candidate_sha256":"a"*64,"image_id":"img-sha256-"+"b"*64}])),
    (".json",json.dumps({"images":[{"sha256":True}]})),
    (".json",json.dumps({"schema":"alpr.eval_sorting_manifest.v2","records":{}})),
    (".csv","model_sha256\n"+"a"*64),
    pytest.param(".csv","sha256\n"+"a"*150000,id="oversized-csv-field"),
    (".csv","candidate_sha256;source_image_id\n"+"a"*64+";img-sha256-"+"b"*64),
])
def test_reject_invalid_or_ambiguous_lists_atomically(tmp_path,suffix,value):
    p=tmp_path/("bad"+suffix);p.write_text(value,encoding="utf-8")
    with pytest.raises(ValueError):exclusions.read_list(p)


def test_external_scan_without_models_preserves_independence_gate(tmp_path):
    src=tmp_path/"source";blocked=image(src/"a/same.png","red");allowed=image(src/"b/same.png","blue")
    source=write_list(tmp_path/"list.txt",[sha256_file(blocked),"f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[],buckets=["ZBIOR"],exclusion_sources=[source])
    try:
        assert s.counts()["total"]==2 and s.counts()["eligible"]==1
        assert s.current["source_path"]==str(allowed)
        i=next(i for i,r in enumerate(s.state["records"]) if r["source_path"]==str(blocked))
        assert s.record(i)["decision"]=="excluded_external_list" and s.exclusion_reasons(i)
        with pytest.raises(ValueError):s.assign("ZBIOR",index=i)
        s.assign("ZBIOR");s.flush()
        assert not s.state["inventory_complete"] and not s.state["independence"]["ok"]
        with pytest.raises(ValueError):s.copy_labeled()
        assert not (s.output/"ZBIOR").exists()
        manifest=json.loads((s.output/"sorting_manifest.json").read_text(encoding="utf-8"))
        assert manifest["exclusion_sources"]==[source] and not manifest["inventory_complete"]
    finally:s.close()
    s=SortingSession.resume(tmp_path/"out")
    try:
        assert s.exclusion_sources==[source] and s.counts()["labeled"]==1 and s.counts()["eligible"]==1
    finally:s.close()


def test_60_allowed_photos_copy_with_model_filters_and_unique_names(tmp_path):
    src=tmp_path/"source"
    paths=[image(src/("a/same.png" if n==2 else "b/same.png" if n==3 else f"sub/{n:03d}.png"),(n,n*3%255,n*7%255)) for n in range(63)]
    (src/"duplicate.png").write_bytes(paths[-1].read_bytes())
    (src/"broken.jpg").write_bytes(b"broken")
    pkg=read_package(model_package(tmp_path/"model.alprmodel",{sha256_file(paths[0]):["train"]}))
    source=write_list(tmp_path/"previous.txt",[sha256_file(paths[1])])
    before={p:sha256_file(p) for p in paths}
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["F6_NOWE"],experiment_contract=experiment_contract(pkg),exclusion_sources=[source])
    try:
        c=s.counts();assert (c["total"],c["excluded_total"],c["eligible"])==(65,4,61)
        assert c["excluded_model_overlap"]==1 and c["excluded_external_list"]==1 and c["duplicate_candidate"]==1 and c["unreadable"]==1
        for pos in range(59):s.go_to(pos);s.assign("F6_NOWE")
        with pytest.raises(ValueError,match="60"):s.copy_labeled()
        assert not (s.output/"F6_NOWE").exists()
        s.go_to(59);s.assign("F6_NOWE");result=s.copy_labeled()
        assert result["copied"]==60
        copied=list((s.output/"F6_NOWE").glob("*.png"));assert len(copied)==60
        hashes={sha256_file(p) for p in copied};assert len(hashes)==60
        assert sha256_file(paths[0]) not in hashes and sha256_file(paths[1]) not in hashes
        assert len([p for p in copied if p.name.startswith("same_")])==2
        manifest=json.loads((s.output/"sorting_manifest.json").read_text(encoding="utf-8"))
        assert manifest["selected_image_sha256"]==sorted(hashes)
        assert manifest["exclusion_sources"][0]["file_sha256"]==source["file_sha256"]
        assert {r["image_id"] for r in manifest["records"] if r["decision"]=="labeled"}=={"img-sha256-"+h for h in hashes}
        assert all(sha256_file(p)==h for p,h in before.items())
    finally:s.close()
    s=SortingSession.resume(tmp_path/"out")
    try:assert s.counts()["copied"]==60 and s.copy_labeled()["unchanged"]==60
    finally:s.close()


def test_changed_list_recheck_keeps_labels_history_and_resume(tmp_path,candidates):
    src,pkg=candidates
    listing=tmp_path/"old.txt";source=write_list(listing,["f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],experiment_contract=experiment_contract(pkg),exclusion_sources=[source])
    i=s.current_index;s.assign("K");saved=copy.deepcopy(s.draft["labels"]);history=copy.deepcopy(s.draft["history"])
    chosen=s.current["candidate_sha256"];write_list(listing,["f"*64,chosen])
    assert s.check_exclusions()["ok"] and s.draft["labels"]==saved  # cached verified index
    with pytest.raises(ValueError):s.copy_labeled()
    assert not (s.output/"K").exists()
    s.close();s=SortingSession.resume(tmp_path/"out")
    try:
        assert not s.check_exclusions()["ok"] and s.draft["labels"]==saved
        assert s.draft["history"]==history
        s.recheck_exclusions()
        assert s.check_exclusions()["ok"] and i not in s.positions and s.draft["labels"]==saved
        assert s.record(i)["retained_excluded_label"] and s.counts()["retained_excluded_labels"]==1
        with pytest.raises(ValueError):s.assign("K",index=i)
        with pytest.raises(ValueError):s.copy_labeled()
        s.clear_label(index=i);s.undo()
        assert s.draft["labels"]==saved
        with pytest.raises(ValueError):s.copy_labeled()
        s.clear_label(index=i);s.go_to(0);s.assign("K");s.copy_labeled()
        assert all(sha256_file(p)!=chosen for p in (s.output/"K").glob("*.png"))
        fresh=copy.deepcopy(s.draft)
        listing.write_text("not a hash")
        with pytest.raises(ValueError):s.recheck_exclusions()
        assert s.draft==fresh
    finally:s.close()
    s=SortingSession.resume(tmp_path/"out")
    try:
        assert s.counts()["copied"]==1 and not s.check_exclusions()["ok"]
        assert s.record(i)["decision"]=="excluded_external_list"
    finally:s.close()


def test_changed_source_and_hidden_list_change_block_before_copy(tmp_path,candidates):
    src,pkg=candidates;listing=tmp_path/"list.txt";source=write_list(listing,["f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],experiment_contract=experiment_contract(pkg),exclusion_sources=[source])
    try:
        s.assign("K");chosen=s.current["candidate_sha256"];stamp=listing.stat()
        write_list(listing,[chosen]);os.utime(listing,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
        with pytest.raises(ValueError):s.copy_labeled()
        assert not (s.output/"K").exists()
        write_list(listing,["f"*64]);s.recheck_exclusions()
        Path(s.current["source_path"]).write_bytes(b"changed")
        with pytest.raises(ValueError,match="zmienił"):s.copy_labeled()
        assert not list(s.output.rglob("*.png"))
    finally:s.close()


def test_model_and_external_hits_are_additive_not_double_counted(tmp_path,candidates):
    src,pkg=candidates
    a=write_list(tmp_path/"one.txt",[sha256_file(src/"0_znany.png"),sha256_file(src/"1_nowy.png")])
    b=write_list(tmp_path/"two.txt",[sha256_file(src/"1_nowy.png")])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],experiment_contract=experiment_contract(pkg),exclusion_sources=[a,b])
    try:
        c=s.counts()
        assert c["exclusion_unique_sha"]==2 and c["external_file_hits"]==3
        assert (c["total"],c["excluded_total"],c["eligible"])==(5,4,1)
        assert len(s.exclusion_reasons(0))==2  # model plus external list
        assert len(s.exclusion_reasons(1))==2  # two lists, one excluded file
    finally:s.close()


def test_resume_rejects_dropped_external_sources(tmp_path,candidates):
    src,pkg=candidates;source=write_list(tmp_path/"list.txt",["f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],exclusion_sources=[source]);s.close()
    path=tmp_path/"out/sorting_draft.json";doc=json.loads(path.read_text(encoding="utf-8"));doc["exclusion_sources"]=[]
    path.write_text(json.dumps(doc),encoding="utf-8")
    with pytest.raises(ValueError,match="wykaz"):SortingSession.resume(tmp_path/"out")


def test_interrupted_initial_scan_already_contains_exclusion_pins(tmp_path,monkeypatch):
    src=tmp_path/"source";p=image(src/"a.png","red");image(src/"b.png","blue")
    source=write_list(tmp_path/"list.txt",[sha256_file(p)])
    with monkeypatch.context() as failure:
        failure.setattr(SortingSession,"_convert_v1",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("private interruption")))
        with pytest.raises(RuntimeError):SortingSession.scan(src,tmp_path/"out",[],exclusion_sources=[source])
    raw=json.loads((tmp_path/"out/sorting_session.json").read_text(encoding="utf-8"))
    assert raw["exclusion_sources"]==[source]
    s=SortingSession.resume(tmp_path/"out")
    try:
        assert s.counts()["eligible"]==1 and s.current["candidate_sha256"]!=sha256_file(p)
    finally:s.close()


def test_list_change_before_publication_retains_draft_and_safe_retry(tmp_path,candidates,monkeypatch):
    src,pkg=candidates;path=tmp_path/"list.txt";source=write_list(path,["f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],experiment_contract=experiment_contract(pkg),exclusion_sources=[source])
    try:
        i=s.current_index;h=s.current["candidate_sha256"];s.assign("K")
        begin=s._begin_journal
        def change_after_stage(payload):
            begin(payload)
            write_list(path,["f"*64,h])
        monkeypatch.setattr(s,"_begin_journal",change_after_stage)
        with pytest.raises(ValueError):s.copy_labeled()
        assert s.draft["copy_status"]=="interrupted"  # copied files are not an approved set
        assert not json.loads((s.output/"sorting_manifest.json").read_bytes())["exclusion_status"]["ok"]
        assert s.draft["labels"][str(i)]=="K"
        monkeypatch.setattr(s,"_begin_journal",begin)
        s.recheck_exclusions();s.clear_label(index=i);s.go_to(0);s.assign("K")
        result=s.copy_labeled()
        assert result["copied"]==1 and not s.pending_copy
        assert not list(s.output.rglob("*.tmp"))
        assert all(sha256_file(p)!=h for p in (s.output/"K").glob("*.png"))
    finally:s.close()


def test_new_exclusion_after_export_changes_copies_only_at_explicit_cta(tmp_path,candidates):
    src,pkg=candidates;listing=tmp_path/"used.txt";source=write_list(listing,["f"*64])
    s=SortingSession.scan(src,tmp_path/"out",[pkg],buckets=["K"],experiment_contract=experiment_contract(pkg),exclusion_sources=[source])
    try:
        index=s.current_index;chosen=s.current["candidate_sha256"];s.assign("K");s.copy_labeled()
        previous=next((s.output/"K").glob("*.png"));original=previous.read_bytes()
        write_list(listing,[chosen]);s.recheck_exclusions()
        assert previous.read_bytes()==original and s.record(index)["retained_excluded_label"]
        with pytest.raises(ValueError):s.copy_labeled()
        s.clear_label(index=index);s.go_to(0);s.assign("K")
        result=s.copy_labeled()
        assert result["copied"]==1 and result["removed"]==1
        assert not previous.exists() and len(list((s.output/"K").glob("*.png")))==1
        assert all(sha256_file(p)!=chosen for p in (s.output/"K").glob("*.png"))
    finally:s.close()


def test_native_import_scan_no_models_stale_list_recheck(tmp_path,monkeypatch):
    from alpr_eval_sorter.ui import SorterApp,filedialog
    from test_ui import drain
    src=tmp_path/"source";p=image(src/"a.png","red");image(src/"sub/b.png","blue")
    listing=tmp_path/"used.txt";write_list(listing,[sha256_file(p),"f"*64])
    monkeypatch.setattr(filedialog,"askopenfilenames",lambda **kw:(str(listing),))
    root=tk.Tk();app=SorterApp(root);errors=[]
    root.report_callback_exception=lambda *args:errors.append(args)
    try:
        app.choose_exclusions();drain(app)
        assert not app.packages and len(app.exclusion_sources)==1
        assert "2" in app.exclusion_info.get()
        root.geometry("900x650");drain(app)
        assert app.scan_button.winfo_rooty()+app.scan_button.winfo_height()<app.status_label.winfo_rooty()
        root.geometry("1180x830");drain(app)
        assert app.package_table.cget("height")==4
        write_list(listing,[sha256_file(p),"e"*64])
        app.choose_exclusions();drain(app)
        assert len(app.exclusion_sources)==1 and app.exclusion_sources[0]["file_sha256"]==sha256_file(listing)
        app.source_var.set(str(src));app.output_var.set(str(tmp_path/"out"));app.buckets=["F6_NOWE"]
        app.scan_button.invoke();drain(app)
        assert app.session and app.session.counts()["eligible"]==1
        assert all(part in app.stats_var.get() for part in ("Znaleziono: 2","Wykluczono: 1","Dostępne: 1","Wybrano: 0/60"))
        app.bucket_buttons[0].invoke();drain(app)
        assert "1/60" in app.stats_var.get() and app.copy_button.instate(["disabled"])
        write_list(listing,[sha256_file(p),app.session.current["candidate_sha256"]])
        app._exclusion_poll_at=0;root.update()
        assert app.session.check_exclusions()["ok"]  # no cyclic folder check
        app.scan_button.invoke();drain(app)
        assert app.session.counts()["eligible"]==0 and app.session.counts()["retained_excluded_labels"]==1
        assert app.bucket_buttons[0].instate(["disabled"])
        assert "0/60" in app.stats_var.get()
        app.show_excluded();root.update()
        top=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
        assert top.winfo_exists();top.destroy()
        app.reset_session();drain(app);app.resume();drain(app)
        assert app.session.counts()["retained_excluded_labels"]==1
        assert app.session.current["decision"]=="excluded_external_list"
        assert not errors
    finally:
        app.close();drain(app)
