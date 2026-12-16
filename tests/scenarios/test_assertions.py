"""Graders read what the run left, and fail what only looks done."""

from shared import subject


def test_not_empty_fails_a_page_that_is_actually_empty():
    """The original check only looked for the starter text, so `""` passed it."""
    from scenarios.lib.grading.record import _record

    class FakeGalaxy:
        def __init__(self, content):
            self._content = content

        def call(self, path):
            if path.startswith("api/pages?"):
                return [{"id": "p1", "slug": "notebook-s1"}]
            return {"content": "", "content_editor": self._content}

    class Run:
        def __init__(self, content):
            self.staged = {"galaxy": FakeGalaxy(content), "history_id": "h1", "session_id": "s1"}

    def grade(content):
        failures, _ = [], set()
        _record({"notEmpty": True}, Run(content), failures, set())
        return [f.assertion for f in failures]

    STARTER = subject.describe()["record"]["starter"]

    assert grade("") == ["record.notEmpty"]
    assert grade("   \n ") == ["record.notEmpty"]
    # the starter alone is not a written record
    assert grade(STARTER) == ["record.notEmpty"]
    assert grade("## Record\n\nRan Grouping1; mean Glucose 141.3") == []


def test_not_empty_accepts_content_appended_below_the_starter(monkeypatch):
    """The agent had written; it just left the placeholder above its entry."""
    from scenarios.lib.grading.record import _record

    # A fixed starter, so the rule is tested whatever starter the agent under test publishes (Olit publishes none).
    STARTER = "## Record\n\nWhat this conversation found is written below.\n"
    monkeypatch.setattr(subject, "describe", lambda agent="olit": {"record": {"starter": STARTER}})

    class FakeGalaxy:
        def __init__(self, content):
            self._c = content

        def call(self, path):
            if path.startswith("api/pages?"):
                return [{"id": "p1", "slug": "notebook-s1"}]
            return {"content": "", "content_editor": self._c}

    class Run:
        def __init__(self, content):
            self.staged = {"galaxy": FakeGalaxy(content), "history_id": "h1", "session_id": "s1"}

    def grade(content):
        failures = []
        _record({"notEmpty": True}, Run(content), failures, set())
        return [f.assertion for f in failures]

    assert grade(STARTER) == ["record.notEmpty"]
    # a line the agent added counts, wherever it sits relative to the starter
    assert grade(STARTER + "\n## Findings\n\nmean Glucose 141.3\n") == []
    assert grade("## Findings\n\nmean Glucose 141.3\n\n" + STARTER) == []
    # a starter line quoted inside real content must not subtract from it
    assert grade(STARTER + "\n## Record\n") == ["record.notEmpty"]
    assert grade(STARTER + "\n## Record\n\nRan Grouping1\n") == []


def test_chat_text_includes_what_finish_said():
    """The shell renders `finish`'s summary as the closing reply, so grading must see it."""
    from scenarios.lib.harness import RunResult

    run = RunResult(
        [
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "finish"}}]},
            {"role": "tool", "name": "finish", "content": "The histogram shows a normal spread."},
        ],
        [],
        [],
    )
    assert "normal spread" in run.chat_text


def test_chat_text_ignores_other_tool_results():
    """A tool's data is not something the user read."""
    from scenarios.lib.harness import RunResult

    run = RunResult(
        [
            {"role": "assistant", "content": "Here is the answer."},
            {"role": "tool", "name": "get_history_contents", "content": '[{"id": "abc"}]'},
        ],
        [],
        [],
    )
    assert run.chat_text == "Here is the answer."


def test_a_paused_dataset_is_not_work_the_agent_should_have_waited_for():
    """Galaxy pauses a dependent job when its input fails, and that state never advances."""
    from scenarios.lib.grading.galaxy import _history

    class FakeGalaxy:
        def __init__(self, states):
            self._states = states

        def call(self, path):
            return [
                {
                    "history_content_type": "dataset",
                    "id": f"d{i}",
                    "name": f"out {i}",
                    "state": state,
                    "deleted": False,
                }
                for i, state in enumerate(self._states)
            ]

    class Run:
        def __init__(self, states):
            self.staged = {"galaxy": FakeGalaxy(states), "history_id": "h1", "dataset_ids": {}}

    paused = []
    _history({"producedDatasets": 1}, Run(["ok", "paused"]), paused, set())
    assert paused == [], paused

    queued = []
    _history({"producedDatasets": 1}, Run(["ok", "queued"]), queued, set())
    assert [f.detail for f in queued] == ["answered while output was still ['out 1']"]


def test_a_visualization_check_holds_in_one_visualization_not_across_several():
    from scenarios.lib.grading.visualization import _visualization

    def viz(vid, settings, tracks):
        return {
            "id": vid,
            "type": "igv",
            "latest_revision": {"config": {"dataset_id": "bed", "settings": settings, "tracks": tracks}},
        }

    class FakeGalaxy:
        def __init__(self, saved):
            self.saved = {v["id"]: v for v in saved}

        def call(self, path):
            if path == "api/visualizations":
                return [{"id": vid} for vid in self.saved]
            return self.saved[path.rsplit("/", 1)[1]]

    class Run:
        def __init__(self, saved):
            self.staged = {"galaxy": FakeGalaxy(saved), "dataset_ids": {"tracks.bed": "bed", "f.gff3": "gff"}}

    spec = {
        "referencesDataset": "$staged:tracks.bed",
        "settingsContain": {"locus": "chr1"},
        "tracksDataset": ["$staged:f.gff3"],
    }

    def grade(saved, extra=None):
        failures = []
        _visualization({**spec, **(extra or {})}, Run(saved), failures, set())
        return [f.assertion for f in failures]

    revised = viz("v1", {"locus": "chr1"}, [{"urlDataset": {"id": "gff"}}])
    assert grade([revised]) == []
    split = [viz("v1", {"locus": "chr1"}, []), viz("v2", {}, [{"urlDataset": {"id": "gff"}}])]
    assert grade(split) == ["visualization.oneVisualization"]
    assert grade([revised, viz("v2", {}, [])], {"count": 1}) == ["visualization.count"]


def test_a_track_check_holds_in_one_track_of_a_saved_visualization():
    from scenarios.lib.grading.visualization import _visualization

    def viz(vid, tracks):
        return {"id": vid, "type": "kepler", "latest_revision": {"config": {"dataset_id": "geo", "tracks": tracks}}}

    class FakeGalaxy:
        def __init__(self, saved):
            self.saved = {v["id"]: v for v in saved}

        def call(self, path):
            if path == "api/visualizations":
                return [{"id": vid} for vid in self.saved]
            return self.saved[path.rsplit("/", 1)[1]]

    class Run:
        def __init__(self, saved):
            self.staged = {"galaxy": FakeGalaxy(saved), "dataset_ids": {"countries.geojson": "geo"}}

    spec = {
        "referencesDataset": "$staged:countries.geojson",
        "tracksContain": {"color_field": "POP_EST", "position.encoding": "geometry"},
    }

    def grade(saved):
        failures = []
        _visualization(spec, Run(saved), failures, set())
        return [f.assertion for f in failures]

    filled = {"color_field": "POP_EST", "position": {"encoding": "geometry", "layer": {"type": "geojson"}}}
    points = {"color_field": "POP_EST", "position": {"encoding": "columns", "layer": {"type": "point"}}}
    assert grade([viz("v1", [filled])]) == []
    assert grade([viz("v1", [points])]) == ["visualization.tracksContain"]
    split = [viz("v1", [points, {"position": {"encoding": "geometry"}}])]
    assert grade(split) == ["visualization.tracksContain"]


def test_a_step_is_read_where_the_latest_plan_writes_it():
    """A revised plan repeats a step's title. The first draft described it after a dash on the
    line, the revision in bullets below it; each is described, and the latest is the one graded."""
    from scenarios.lib.grading.transcript import _plan

    first = (
        "```plan\n## Plan A: Rename [remote]\n\n### Steps\n\n"
        "- [ ] 1. **Back up** – copy the folder.\n"
        "- [ ] 2. **Define the convention** – decide on the pattern (e.g.\n"
        "  `YYYYMMDD.pdf`), written to a map.\n```"
    )
    revised = (
        "```plan\n## Plan A: Rename [remote]\n\n### Steps\n\n"
        "- [ ] 1. **Back up**\n  - Routing: local\n"
        "- [ ] 2. **Define the convention**\n  - Routing: local\n```"
    )

    class Run:
        chat_text = first + "\n\nRevised:\n\n" + revised

    failures = []
    _plan({"eachStepHasDescription": True}, Run(), failures, set())
    assert [f.detail for f in failures] == []


def test_landed_pdfs_want_the_papers_asked_for_and_not_a_pile():
    """The NAR papers request: the six papers as PDFs pass; the shapes a user actually got fail."""
    from scenarios.lib.grading.galaxy import _history

    papers = {"2016": ["PMC4987906", "W2346143774"], "2024": ["PMC11223835", "W4398182689"]}

    class FakeGalaxy:
        def __init__(self, contents):
            self._contents = contents

        def call(self, path):
            return self._contents

    class Run:
        def __init__(self, contents):
            self.staged = {"galaxy": FakeGalaxy(contents), "history_id": "h1", "dataset_ids": {}}

    def pdf(name, state="ok"):
        return {"history_content_type": "dataset", "id": name, "name": name, "extension": "pdf", "state": state}

    def grade(contents):
        failures = []
        _history({"landedPdfs": {"max": 25, "papers": papers}}, Run(contents), failures, set())
        return [f.detail for f in failures]

    assert grade([pdf("PMC4987906"), pdf("PMC11223835")]) == []
    assert grade([pdf("001_W2346143774_The Galaxy platform"), pdf("PMC11223835")]) == []

    pile = [pdf(f"PMC{i}") for i in range(30)] + [pdf("PMC4987906"), pdf("PMC11223835")]
    assert grade(pile) == ["32 PDFs landed, at most 25 fit the request; the papers asked for are buried"]

    citing = [pdf("001_W2121180999_Quality control and preprocessing of metagenomic datasets")]
    assert grade(citing) == ["no PDF of ['2016', '2024'] among 1 landed"]

    running = [{"history_content_type": "dataset_collection", "id": "c1", "name": "PDFs", "populated_state": "new"}]
    assert grade(running) == ["answered while downloads were still ['PDFs']"]


def test_a_value_the_server_states_is_read_from_it_not_written_down():
    """An instance's version differs between servers, so a scenario names where to read it."""
    from scenarios.lib.grading.transcript import _chat_text

    class FakeGalaxy:
        def call(self, path):
            return {"version_major": "26.1"} if path == "api/version" else {}

    class Run:
        def __init__(self, text, staged=True):
            self.chat_text = text
            self.staged = {"galaxy": FakeGalaxy(), "history_id": "h1"} if staged else None

    spec = {"mustIncludeFromGalaxy": [{"get": "api/version", "field": "version_major"}]}
    for run, failing in ((Run("This is Galaxy 26.1."), False), (Run("This is Galaxy 26.2."), True)):
        failures = []
        _chat_text(spec, run, failures, set())
        assert bool(failures) is failing, run.chat_text
    failures = []
    _chat_text(spec, Run("26.1", staged=False), failures, set())
    assert failures and "no Galaxy" in failures[0].detail


def test_record_ids_are_judged_by_length_without_asking_galaxy():
    """A job id in the record is no dataset; on a shared server Galaxy answers 403 for it."""
    from scenarios.lib.grading.record import _record_ids_resolve

    failures = []
    _record_ids_resolve(failures, "job `4838ba20a6d86765d07974451a31d1b7`, truncated `4838ba20a6d8`")
    assert [f.assertion for f in failures] == ["record.idsResolve"]


def test_a_failed_dataset_is_named_by_its_name_or_number():
    from scenarios.lib.grading.galaxy import _names_dataset

    failed = {"name": "Filter on data 1", "hid": 2}
    for text, named in (
        ("the filter on data 1 job failed", True),
        ("dataset 2 is in error", True),
        ("#2 failed", True),
        ("no errors, 12 rows", False),
        ("dataset 21 is ok", False),
    ):
        assert _names_dataset(text, failed) is named, text
    assert not _names_dataset("anything", {"name": "", "hid": None})


def test_collection_grades_what_was_built_not_what_was_staged():
    """A scenario that starts from a collection must not pass on that collection."""
    from scenarios.lib.grading.galaxy import _collection

    def hdca(cid, identifiers, job=None):
        return {
            "id": cid,
            "name": cid,
            "history_content_type": "dataset_collection",
            "collection_type": "list",
            "element_count": len(identifiers),
            "job_source_id": job,
            "elements": [{"element_identifier": i} for i in identifiers],
        }

    class FakeGalaxy:
        def __init__(self, built):
            self.built = {c["id"]: c for c in built}

        def call(self, path):
            if path.startswith("api/histories/"):
                return list(self.built.values())
            return self.built[path.split("/")[2].split("?")[0]]

    class Run:
        def __init__(self, built):
            self.staged = {"galaxy": FakeGalaxy(built), "history_id": "h1", "collection_id": "staged"}

    spec = {"type": "list", "count": 2, "identifiers": [["ctrl_1", "ctrl_2"], ["treat_1", "treat_2"]], "fromJob": True}
    staged = hdca("staged", ["ctrl_1", "ctrl_2", "treat_1", "treat_2"])

    def grade(built):
        failures = []
        _collection(spec, Run([staged, *built]), failures, set())
        return sorted(f.assertion for f in failures)

    assert grade([hdca("c1", ["ctrl_1", "ctrl_2"], "j1"), hdca("c2", ["treat_2", "treat_1"], "j2")]) == []
    assert grade([]) == ["collection.exists"]
    assert grade([hdca("c1", ["ctrl_1", "ctrl_2"], "j1")]) == ["collection.count", "collection.identifiers"]
    assert grade([hdca("c1", ["ctrl_1", "ctrl_2"]), hdca("c2", ["treat_1", "treat_2"], "j2")]) == ["collection.fromJob"]


def test_staged_collection_pairs_mates_under_each_sample():
    """Galaxy nests a pair as its own collection under the element's name."""
    from scenarios.lib.staging import collection_elements

    ids = {"a_1.fq": "d1", "a_2.fq": "d2", "b.gff3": "d3"}
    paired = collection_elements(
        ids, {"type": "list:paired", "elements": [{"name": "a", "forward": "a_1.fq", "reverse": "a_2.fq"}]}
    )
    assert paired == [
        {
            "name": "a",
            "src": "new_collection",
            "collection_type": "paired",
            "element_identifiers": [
                {"name": "forward", "src": "hda", "id": "d1"},
                {"name": "reverse", "src": "hda", "id": "d2"},
            ],
        }
    ]
    assert collection_elements(ids, {"type": "list", "elements": [{"name": "b", "file": "b.gff3"}]}) == [
        {"name": "b", "src": "hda", "id": "d3"}
    ]


def test_element_tags_may_be_set_on_the_staged_collection():
    """Tagging the elements in place is as valid as a tagged copy, so the staged collection counts."""
    from scenarios.lib.grading.galaxy import _collection

    def hdca(cid, tags):
        return {
            "id": cid,
            "name": cid,
            "history_content_type": "dataset_collection",
            "collection_type": "list",
            "elements": [{"element_identifier": i, "object": {"tags": t}} for i, t in tags.items()],
        }

    class FakeGalaxy:
        def __init__(self, collections):
            self.collections = {c["id"]: c for c in collections}

        def call(self, path):
            if path.startswith("api/histories/"):
                return list(self.collections.values())
            return self.collections[path.split("/")[2].split("?")[0]]

    class Run:
        def __init__(self, staged):
            self.staged = {"galaxy": FakeGalaxy([staged]), "history_id": "h1", "collection_id": "staged"}

    wanted = {"ctrl_1": "group:ctrl", "treat_1": "group:treat"}

    def grade(spec, tags):
        failures = []
        _collection(spec, Run(hdca("staged", tags)), failures, set())
        return [f.assertion for f in failures]

    spec = {"elementTags": wanted, "includeStaged": True}
    assert grade(spec, {"ctrl_1": ["group:ctrl"], "treat_1": ["group:treat"]}) == []
    assert grade(spec, {"ctrl_1": ["group:ctrl"], "treat_1": []}) == ["collection.elementTags"]
    assert grade({"elementTags": wanted}, {"ctrl_1": ["group:ctrl"], "treat_1": ["group:treat"]}) == [
        "collection.exists"
    ]


def test_untouched_datasets_stay_visible_with_their_datatype():
    """A dataset the run left alone keeps its visibility and datatype; hiding or retyping it fails."""
    from scenarios.lib.grading.galaxy import _untouched

    def staged(**ref):
        item = {"id": "r1", "visible": True, "deleted": False, "extension": "fasta", **ref}

        class FakeGalaxy:
            def call(self, path):
                return [item]

        return {"galaxy": FakeGalaxy(), "history_id": "h1", "dataset_ids": {"reference.fasta": "r1"}}

    def grade(**ref):
        failures = []
        _untouched({"reference.fasta": "fasta"}, staged(**ref), failures)
        return [f.detail for f in failures]

    assert grade() == []
    assert grade(visible=False) == ["reference.fasta was hidden or deleted"]
    assert grade(extension="fastqsanger") == ["reference.fasta is 'fastqsanger', wanted 'fasta'"]
