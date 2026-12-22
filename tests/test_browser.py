"""Browser regression test for Quantum Nodes, against a fixed six-paper fixture.

The fixture is a frozen copy of the six approved records that mention Physical activity, so the
counts below do not move when the live dataset grows. Skipped when Playwright is not installed.

Run: pytest -q -m browser   (one-time setup: pip install playwright && playwright install chromium)
"""
import os
import re
import socket
import threading
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

FIXTURE = Path(__file__).parent / "fixtures" / "physical_activity.jsonl"
RECORD = "2f50ed8247"   # Physical activity as an adjusted confounder; another paper makes it the exposure
VARIABLE = "Physical activity"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import uvicorn
    from app import db, export, monitor

    db.reset_for_tests(str(tmp_path_factory.mktemp("browser") / "t.db"))
    monitor.RESEND_API_KEY = ""   # no alert e-mails from the test server
    # Load the fixture first: the app's own startup import only fills an empty database.
    assert export.import_dataset(str(FIXTURE)) == 6

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not srv.started:
        assert time.time() < deadline, "test server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(5)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        except sync_api.Error:   # no bundled Chromium: fall back to an installed Chrome
            b = p.chromium.launch(channel="chrome")
        yield b
        b.close()


@pytest.fixture(autouse=True)
def close_test_pages(browser):
    yield
    for context in browser.contexts:
        context.close()


def new_page(browser, **kwargs):
    page = browser.new_page(**kwargs)
    vendor = os.getenv("OPENDAG_TEST_ASSETS")
    if vendor:
        page.route(re.compile(r"^https://(?:cdnjs.cloudflare.com|unpkg.com)/"),
                   lambda route: route.fulfill(path=Path(vendor) / route.request.url.rsplit("/", 1)[-1],
                                               content_type="text/javascript"))
    return page


def test_quantum_node_record_to_network_and_back(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect

    page.goto(f"{server}/#/record/{RECORD}")
    expect(page.locator("#r-title")).not_to_be_empty()

    # One DAG: the paper's own graph is shown; the cross-paper neighborhood stays closed.
    expect(page.locator("#cy")).to_be_visible()
    expect(page.locator("#r-network")).to_be_hidden()
    assert page.locator("#view-record canvas:visible").count() > 0
    assert page.locator("#r-quantum canvas:visible").count() == 0

    # The legend explains the ring once the cross-paper data has loaded.
    expect(page.locator("#legend-quantum")).to_be_visible()

    # Keyboard route: the picker lists Physical activity under Quantum Nodes.
    picker = page.locator("#var-pick")
    option = picker.locator('optgroup[label="Quantum Nodes"] option', has_text=VARIABLE)
    expect(option).to_have_count(1)
    picker.focus()
    picker.select_option(option.get_attribute("value"))
    detail = page.locator("#node-detail")
    expect(detail.locator("h3")).to_have_text(VARIABLE)
    expect(detail.locator(".tag.quantum")).to_be_visible()

    # Explore Quantum Node opens Network on the variable and its direct neighbors.
    detail.get_by_role("link", name="Explore Quantum Node").click()
    expect(page).to_have_url(f"{server}/#/network/{VARIABLE.replace(' ', '%20')}")
    expect(page.locator("#view-network")).to_be_visible()
    expect(page.locator("#net-search")).to_have_value(VARIABLE)
    expect(page.locator("#net-neighbors")).to_be_checked()
    count = page.locator("#net-count")
    focused = re.compile(r"^1 of (\d+) nodes \+ \d+ neighbors$")
    expect(count).to_have_text(focused)
    total = int(focused.match(count.inner_text()).group(1))

    # Reset restores the full network and leaves the focus URL.
    page.locator("#net-reset").click()
    expect(count).to_have_text(f"{total} of {total} nodes")
    expect(page.locator("#net-search")).to_have_value("")
    expect(page.locator("#net-neighbors")).not_to_be_checked()
    expect(page).to_have_url(f"{server}/#/network")

    assert not errors, errors


def test_quantum_filter_splits_into_roles_and_arrows(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    page.goto(f"{server}/#/network")
    expect = sync_api.expect
    count = page.locator("#net-count")
    expect(count).to_have_text(re.compile(r"^\d+ of \d+ nodes$"))

    total = int(count.inner_text().split(" of ")[1].split()[0])

    def kind_count(kind):
        if kind == "all":
            return total
        text = page.locator(f'[data-kind="{kind}"] .kind-n').inner_text()
        return int(text.strip("()"))

    def pick(kind):
        page.locator(f'[data-kind="{kind}"]').click()
        expect(page.locator(f'[data-kind="{kind}"]')).to_have_attribute("aria-pressed", "true")
        return int(count.inner_text().split(" of ")[0])

    quantum, roles, reverse = kind_count("quantum"), kind_count("roles"), kind_count("reverse")
    assert roles >= 1   # Physical activity: confounder in five papers, exposure in one
    # Quantum is "either reason", so it covers both lists and counts a variable matching both once.
    assert max(roles, reverse) <= quantum <= roles + reverse
    assert kind_count("quantum") + kind_count("regular") == kind_count("all")

    for kind in ("quantum", "roles", "reverse", "regular", "all"):
        assert pick(kind) == kind_count(kind), kind

    page.locator('[data-kind="roles"]').click()
    page.locator("#net-search").fill(VARIABLE)
    expect(count).to_have_text(re.compile(r"^1 of "))


def test_compare_two_papers_side_by_side(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/network")
    page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
    page.locator("#qn-compare").click()
    expect(page.locator("#r-pair")).to_be_visible()

    # Defaults to two papers that disagree: one confounder, one exposure.
    table = page.locator("#pair-table .pair-table")
    expect(table).to_be_visible()
    role_row = table.locator("tr", has=page.locator("th", has_text=f"Role of {VARIABLE}"))
    roles = sorted(role_row.locator("td b").all_inner_texts())
    assert roles == ["confounder", "exposure"], roles
    expect(page.locator(".pair-context")).to_contain_text("The studies differ")
    page.click("#pair-graphs summary")
    for side in ("a", "b"):
        expect(page.locator(f"#pair-graph-{side} canvas").first).to_be_visible()
        expect(page.locator(f"#pair-check-{side}")).to_contain_text("no cycles")
    expect(page.locator("#r-dags")).to_be_hidden()
    page.click("#pair-graphs summary")
    expect(page.locator("#r-dags")).to_be_visible()
    expect(role_row.locator(".src")).to_have_count(2)   # each role says who stands behind it
    expect(table.locator("tr", has=page.locator("th", has_text="Research question")).locator("td")).to_have_count(2)

    # Choosing a paper reloads its column; the same paper twice is refused.
    a = page.locator("#pair-a")
    other = page.locator("#pair-b").input_value()
    a.select_option(other)
    expect(page.locator("#pair-table")).to_have_text("Choose two different papers.")
    a.select_option(RECORD)
    expect(table.locator("a", has_text="ultra-processed food")).to_have_count(1)
    assert not errors, errors


def test_quantum_page_screens_differences_and_defines_the_model(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/quantum/model")
    expect(page.locator("#q-tiles .tile")).to_have_count(6)
    # Physical activity is the exposure of one paper and a confounder in five: explained by the question.
    row = page.locator("#q-screen tr", has=page.locator("a", has_text=VARIABLE))
    expect(row.locator(".verdict")).to_have_text("Explained by the question")
    expect(page.locator("#q-tiles")).to_contain_text("Candidate disagreements")
    card = page.locator("#q-model-body")
    expect(card).to_contain_text("does not estimate the probability that one variable causes another")
    expect(card.locator("table").last).to_contain_text("Held-out predictions")
    expect(page.locator("#q-timeline")).to_contain_text(f"{VARIABLE} became a Quantum Node")
    assert not errors, errors


def test_propose_an_alternative_and_compare_adjustment(server, browser):
    from app import db
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    record = db.get_record(RECORD)
    node = next(n for n in record["dag"]["nodes"] if n["label"] == VARIABLE)

    page.goto(f"{server}/#/record/{RECORD}")
    dags = page.locator("#cmp-body table").first.locator("tbody tr")
    expect(dags).to_have_count(1)
    expect(page.locator("#impact-body")).not_to_contain_text("Loading")

    # Proposing happens on the Alternative DAGs page.
    page.locator("#cmp-propose").click()
    expect(page).to_have_url(f"{server}/#/models/{RECORD}")
    page.select_option("#model-action", "role")
    page.select_option("#model-node", node["id"])
    page.select_option("#model-role", "mediator")
    page.fill("#model-reason", "Activity may be changed by diet, so it could mediate rather than confound.")
    page.fill("#model-author", "Browser Test")
    page.locator("#model-form button").click()
    expect(page.locator("#model-pick option")).to_have_count(2)   # the page reopens on the new diagram

    page.goto(f"{server}/#/record/{RECORD}")
    expect(dags).to_have_count(2)
    expect(dags.nth(1)).to_contain_text("proposed · unreviewed")
    page.locator('#cmp-body [data-dag="1"]').click()
    expect(page.locator("#cmp-detail")).to_contain_text(f"{VARIABLE}: confounder → mediator")
    expect(page.locator("#cmp-dag canvas").first).to_be_visible()
    expect(page.locator(".adj-table thead th")).to_have_count(3)

    # The proposal shows beside the variable in Network › Compare, and the record itself is unchanged.
    page.goto(f"{server}/#/network")
    page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
    page.locator("#qn-compare").click()
    expect(page.locator("#screen-body .metric")).to_have_count(5)
    expect(page.locator("#model-body")).to_contain_text("Role when used as a covariate")
    expect(page.locator("#alts-body .alt-item").first).to_contain_text("Browser Test")
    expect(page.locator("#alt-open")).to_have_attribute("href", re.compile(r"^#/models/"))
    assert next(n for n in db.get_record(RECORD)["dag"]["nodes"] if n["id"] == node["id"])["role"] == node["role"]
    assert not errors, errors


def test_check_an_arrow_against_the_paper(server, browser, monkeypatch):
    from app import arrow_review, db
    monkeypatch.setattr(arrow_review, "paragraphs", lambda pmcid: ())   # no live Europe PMC fetch
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    record = db.get_record(RECORD)
    edge = record["dag"]["edges"][1]
    page.goto(f"{server}/#/record/{RECORD}")
    page.wait_for_function("state.rec && state.cy")
    page.evaluate(f"select({{type: 'edge', source: '{edge['source']}', target: '{edge['target']}'}})")
    box = page.locator("#arrow-review")
    expect(box).to_contain_text("Not yet reviewed")
    box.locator("select[name=verdict]").select_option("supports")
    box.locator("textarea[name=quote]").fill("this sentence is not in the paper at all")
    box.locator("button[type=submit]").click()
    expect(box.locator(".review-msg")).to_contain_text("not found in the paper")
    box.locator("select[name=verdict]").select_option("reconstruction")
    expect(box.locator("textarea[name=quote]")).to_be_disabled()
    box.locator("input[name=reviewer]").fill("Browser Test")
    box.locator("button[type=submit]").click()
    expect(box).to_contain_text("Reviewed: Reconstruction: not stated in the paper")
    assert db.get_record(RECORD)["dag"] == record["dag"]   # the published diagram is untouched
    # Blind review: a second reviewer does not see the first verdict until saving their own.
    page.evaluate("localStorage.setItem('opendag-blind', '1'); revealed.clear()")
    page.evaluate(f"select({{type: 'edge', source: '{edge['source']}', target: '{edge['target']}'}})")
    expect(box).to_contain_text("1 earlier review is hidden")
    expect(box.locator(".review-list")).to_have_count(0)
    box.locator("select[name=verdict]").select_option("not_found")
    box.locator("input[name=reviewer]").fill("Second Reviewer")
    box.locator("button[type=submit]").click()
    expect(box.locator(".review-list li")).to_have_count(2)
    page.evaluate("localStorage.removeItem('opendag-blind')")
    assert not errors, errors


def test_review_queue_opens_an_arrow(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/review")
    expect(page.locator("#rq-summary")).to_contain_text("Priority 1")
    first = page.locator(".rq-paper .rq-list a").first
    label = first.inner_text()
    first.click()
    expect(page).to_have_url(re.compile(r"#/record/[^/]+/arrow/[^/]+/[^/]+$"))
    expect(page.locator("#node-detail h3")).to_have_text(label.upper().replace("→", "→"), ignore_case=True)
    expect(page.locator("#arrow-review form")).to_be_visible()
    assert page.evaluate("state.cy.edges(':selected').length") == 1
    assert not errors, errors


def test_network_two_hops_paths_and_saved_views(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/network")
    page.wait_for_function("net.graph && net.visible")
    assert page.locator("#net-cluster option").count() > 1
    page.locator("#net-search").fill(VARIABLE)
    page.check("#net-neighbors")
    one = int(re.search(r"\+ (\d+) neighbors", page.inner_text("#net-count")).group(1))
    page.check("#net-twohop")
    two = int(re.search(r"\+ (\d+) neighbors", page.inner_text("#net-count")).group(1))
    assert two > one
    page.locator("#net-detail [data-node]", has_text=VARIABLE).first.click()
    page.locator("#net-path summary").click()
    target = page.evaluate("net.data.links.find(l => l.source === 'Physical activity').target")
    page.select_option("#path-to", target)
    expect(page.locator("#path-out")).to_contain_text("Following the arrows from Physical activity (1 step)")
    assert page.evaluate("net.path.links.size") == 1
    page.click("#net-share")
    url = page.evaluate("location.href")
    assert "mode=twohop" in url and "node=Physical+activity" in url
    again = new_page(browser, viewport={"width": 1300, "height": 900})
    again.on("pageerror", lambda e: errors.append(str(e)))
    again.goto(url)
    again.wait_for_function("net.selected && net.path", timeout=15000)
    assert again.evaluate("[netFilters.elements.mode.value, $('#net-search').value, net.path.to]") == ["twohop", VARIABLE, target]
    assert not errors, errors


def test_target_trial_panel(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/record/{RECORD}")
    body = page.locator("#trial-body")
    expect(body.locator(".tt-table")).to_be_visible()
    expect(body).to_contain_text("Eligibility criteria")
    body.locator("summary", has_text="Correct the specification").click()
    body.locator("textarea[name=contrast]").fill("Intention-to-treat analogue")
    body.locator("input[name=reviewer]").fill("Browser Test")
    body.locator("button[type=submit]").click()
    expect(body).to_contain_text("Last reviewed by Browser Test")
    expect(body.locator("tr", has_text="Causal contrast").locator(".tt-rev")).to_be_visible()
    page.goto(f"{server}/#/review")
    expect(page.locator("#rq-trials")).to_contain_text("1 of 6 target trial specifications reviewed")
    assert not errors, errors


def test_reviewer_splits_a_wrong_merge(server, browser):
    from app import config, db
    config.ADMIN_TOKEN, saved = "test-token", config.ADMIN_TOKEN
    try:
        page = new_page(browser, viewport={"width": 1300, "height": 900})
        expect = sync_api.expect
        page.goto(f"{server}/#/network")
        page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
        detail = page.locator("#net-detail")
        expect(detail).to_contain_text("6 of 6 papers")

        detail.locator(".split-merge summary").click()
        page.select_option("#split-label", "Physical activity level")
        expect(page.locator("#split-name")).to_have_value("Physical activity level")
        page.fill("#split-token", "wrong")
        page.locator("#split-form button").click()
        expect(detail.locator(".split-error")).to_contain_text("admin token")

        page.fill("#split-token", "test-token")
        page.locator("#split-form button").click()
        expect(detail.locator(".split-done")).to_contain_text("from Physical activity to Physical activity level")
        expect(detail.locator("h3")).to_have_text("Physical activity level")
        expect(detail).to_contain_text("2 of 6 papers")

        # The four papers left behind all treat it as a confounder: no longer multiple roles.
        page.locator("#net-back").click()
        page.locator("#net-reset").click()
        page.locator('[data-kind="roles"]').click()
        expect(page.locator("#net-detail .qn-pick", has_text="Physical activity level")).to_have_count(1)
        expect(page.locator("#net-detail .qn-pick", has_text=re.compile(rf"^{VARIABLE}\b(?! level)"))).to_have_count(0)
    finally:
        config.ADMIN_TOKEN = saved
        db.conn().execute("DELETE FROM canonical WHERE source = 'review'")
        db.conn().commit()


def test_paper_diagrams_one_at_a_time_with_cycle_check(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    page.goto(f"{server}/#/network")
    page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
    page.locator("#qn-compare").click()

    check, pick = page.locator("#dag-check"), page.locator("#dag-pick")
    expect(pick.locator("option")).to_have_count(6)
    expect(check).to_contain_text("Checked: no cycles")
    expect(page.locator("#r-dag canvas").first).to_be_visible()
    seen, first = set(), pick.input_value()
    for _ in range(6):   # every paper's own diagram, wrapping round
        expect(check).to_contain_text("Checked: no cycles")
        seen.add((pick.input_value(), check.locator("b").inner_text()))
        page.locator("#dag-next").click()
    assert len({paper for paper, _ in seen}) == 6
    assert {role for _, role in seen} == {"confounder", "exposure"}
    assert pick.input_value() == first   # six steps wrap back to the first paper

    # The cycle check itself: a two-paper "both directions" pair would be a cycle if drawn together.
    nodes = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert page.evaluate("([n, e]) => findCycle(n, e)", [nodes, [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}]]) == ["a", "b", "a"]
    assert page.evaluate("([n, e]) => findCycle(n, e)", [nodes, [{"source": "a", "target": "b"}, {"source": "b", "target": "c"}]]) is None
    assert not errors, errors


def test_scenario_reweights_arrows_and_resets_without_saving(server, browser):
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    writes = []
    page.on("request", lambda r: r.method != "GET" and writes.append(r.url))
    expect = sync_api.expect
    page.goto(f"{server}/#/network")
    page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
    page.locator("#qn-compare").click()
    expect(page.locator("#r-scenario")).to_be_visible()
    pair = sorted(page.locator(f"#sc-{side} option:checked").inner_text().split(" (")[0] for side in "ab")
    assert pair == ["confounder", "exposure"], pair
    confounder_is_a = page.locator("#sc-a option:checked").inner_text().startswith("confounder")

    styled = "() => recordGraph.edges().map(e => e.style('opacity'))"
    as_recorded = page.evaluate(styled)
    assert len(set(as_recorded)) == 1   # every arrow drawn the same before any what-if

    page.locator("#sc-weight").fill("0" if confounder_is_a else "100")   # all weight on the confounder reading
    expect(page.locator("#sc-readout")).to_contain_text("Leaning towards confounder")
    expect(page.locator("#sc-changes")).to_contain_text("arrows only exposure papers draw")
    faded = page.evaluate(styled)
    assert min(map(float, faded)) < 0.2 < max(map(float, faded))

    page.locator("#sc-reset").click()
    expect(page.locator("#sc-weight")).to_have_value("50")
    assert page.evaluate(styled) == as_recorded
    assert writes == []   # nothing was saved


def test_network_display_modes(server, browser):
    page = new_page(browser, viewport={"width": 1280, "height": 850})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{server}/#/network")
    page.wait_for_function("net.graph && net.visible")
    totals = page.evaluate("[net.data.nodes.length, net.data.links.length]")
    page.locator("#net-search").fill(VARIABLE)
    counts = """() => {
        const g = net.graph.graphData();
        return [g.nodes.length, g.links.length, g.nodes.filter(n => !n.contextOnly).length];
    }"""
    assert page.evaluate(counts) == [1, 0, 1]
    page.check("#net-highlight")
    assert page.evaluate(counts) == [*totals, 1]
    assert page.evaluate("net.graph.graphData().links.some(dimLink)")
    page.locator("#net-search").fill("no-such-variable")
    assert page.evaluate(counts) == [*totals, 0]
    sync_api.expect(page.locator("#net-empty")).to_be_visible()
    page.locator("#net-search").fill(VARIABLE)
    page.check("#net-neighbors")
    nodes, links, matches = page.evaluate(counts)
    assert 1 < nodes < totals[0] and links and matches == 1
    assert page.evaluate("net.graph.graphData().links.every(l => !l.source.contextOnly || !l.target.contextOnly)")
    page.click("#net-reset")
    assert page.evaluate(counts) == [*totals, totals[0]]
    assert page.is_checked("#net-isolate")
    assert not errors, errors


def test_dataset_citations_and_history(server, browser):
    page = new_page(browser, viewport={"width": 390, "height": 844})
    page.goto(f"{server}/#/dataset")
    page.click("#citations > summary")
    sync_api.expect(page.locator("#citation-results")).to_contain_text("6 of 6 papers")
    page.goto(f"{server}/#/record/{RECORD}")
    page.click("#adjustment-check > summary")
    sync_api.expect(page.locator("#adjustment-result")).to_contain_text("d-separation")
    page.check("#check-ai")
    sync_api.expect(page.locator("#adjustment-result")).to_contain_text("d-separation")
    page.click("#history > summary")
    sync_api.expect(page.locator("#revisions")).to_contain_text("Version 1")
    page.click("#revisions summary")
    sync_api.expect(page.locator("#revisions pre")).to_contain_text("edges")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_network_study_filters_and_export(server, browser):
    import json
    import networkx as nx

    page = new_page(browser, viewport={"width": 1280, "height": 860})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{server}/#/network")
    expect = sync_api.expect
    expect(page.locator("#scope-count")).to_contain_text("6 of 6 papers")
    page.click("#net-scope summary")
    page.check("#net-audit")
    page.wait_for_function("net.data.scope.audit_legacy")
    assert page.evaluate("net.data.scope.reclassified > 0")
    expect(page.locator("#net-audit-note")).to_be_visible()
    page.locator("#net-year").press("Home")
    first_year = page.locator("#year-readout").inner_text()
    expect(page.locator("#scope-count")).to_contain_text("through " + first_year)
    page.wait_for_function("net.data.scope.through !== null")
    assert page.evaluate("net.data.nodes.every(n => n.papers.every(p => +p.year <= net.data.scope.through))")
    page.select_option("#net-evidence", "quoted")
    page.wait_for_function("net.data.scope.evidence === 'quoted'")
    expect(page.locator("#no-quotes")).to_be_visible()
    assert page.evaluate("net.data.links.every(l => l.sources.every(s => s.origin === 'extracted' && s.quote))")
    page.click("#net-reset")
    page.wait_for_function("net.data.scope.evidence === 'all' && net.data.n_papers === 6")
    page.locator("#net-search").fill(VARIABLE)
    page.check("#net-neighbors")
    with page.expect_download() as download:
        page.click("#net-export")
    graph = nx.read_graphml(download.value.path())
    assert graph.is_directed() and len(graph) == page.evaluate("net.graph.graphData().nodes.length")
    assert graph.number_of_edges() == page.evaluate("net.graph.graphData().links.length")
    assert all(json.loads(data["sources"]) for _, _, data in graph.edges(data=True))
    assert not errors, errors


def test_worked_example_is_separate_and_read_only(server, browser):
    page = new_page(browser, viewport={"width": 390, "height": 844})
    writes = []
    page.on("request", lambda r: r.method != "GET" and writes.append(r.url))
    page.goto(f"{server}/#/case/bmi")
    expect = sync_api.expect
    expect(page.locator("#case-compare")).to_contain_text("Salford")
    expect(page.locator("#case-compare")).to_contain_text("Germany")
    page.select_option("#case-b", "2")
    expect(page.locator("#case-compare")).to_contain_text("AusDiab")
    page.check("#case-select")
    expect(page.locator("#case-result")).to_contain_text("Selection opens")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.uncheck("#case-select")
    expect(page.locator("#case-result")).to_contain_text("full cohort")
    assert not writes


def test_edit_role_preserves_adjustment_and_history(server, browser, monkeypatch):
    from app import config, db

    monkeypatch.setattr(config, "REVIEW_TOKEN", "test-review")
    draft = db.get_record(RECORD)
    draft.update(id="review-test", status="draft", review=None, approved_at=None)
    draft["paper"]["pmcid"] = "test-pmcid"
    draft["dag"]["nodes"].append({"id": "test_role", "label": "Example covariate",
                                  "adjusted": True, "role": "unknown", "snippet": "Adjusted for example covariate"})
    db.save_record(draft)
    page = new_page(browser, viewport={"width": 1180, "height": 860})
    page.goto(f"{server}/#/record/review-test")
    page.select_option("#var-pick", "test_role")
    page.select_option("#edit-role", "mediator")
    page.fill("#review-token", "test-review")
    page.click("#save")
    expect = sync_api.expect
    expect(page.locator("#edit-msg")).to_have_text("Saved.")
    page.click("#history summary")
    expect(page.locator("#revisions")).to_contain_text("Example covariate (unknown, adjusted) changed to Example covariate (mediator, adjusted)")
    saved = db.get_record("review-test")
    assert saved["revision"] == 2
    node = next(n for n in saved["dag"]["nodes"] if n["id"] == "test_role")
    assert node["role_origin"] == "review_edit" and node["adjusted"] and not node["snippet"]


def test_alternative_models(server, browser):
    page = new_page(browser, viewport={"width": 390, "height": 850})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(f"{server}/#/models/{RECORD}/physical_activity")
    page.locator("#model-reason").fill("Consider an alternative timing assumption")
    page.locator("#model-form button").click()
    page.locator("#model-scenario button").click(timeout=8000)
    sync_api.expect(page.locator("#model-scenario [role=status]")).to_have_text(re.compile(".+"))
    page.select_option("#model-action", "comment")
    page.fill("#model-reason", "Check measurement timing")
    page.locator("#model-form button").click()
    sync_api.expect(page.locator("#model-notes")).to_contain_text("Check measurement timing")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors


def test_challenge_a_paper_preview_letter_and_send(server, browser, monkeypatch):
    from app import arrow_review, monitor
    quote = "models were adjusted for physical activity"
    monkeypatch.setattr(arrow_review, "paragraphs", lambda pmcid: (
        {"text": f"All {quote} and age.", "section": "Methods", "paragraph": 1, "cited_pmids": []},))   # no network
    sent = []
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(monitor, "ALERT_EMAIL", "owner@example.org")
    monkeypatch.setattr(monitor, "deliver", lambda to, subject, text, reply_to="": sent.append((subject, text, reply_to)) or True)
    page = new_page(browser, viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect

    page.goto(f"{server}/#/record/{RECORD}")
    page.get_by_role("link", name="Challenge this paper or record").click()
    expect(page.locator("#c-record_id")).to_have_value(RECORD)

    # The questions follow the answer to "Where is the problem?".
    page.get_by_role("radio", name="OpenDAG’s record of it").check()
    expect(page.locator("#c-correction")).to_be_visible()
    expect(page.locator("#c-impact")).to_be_hidden()
    page.get_by_role("radio", name="The paper itself").check()
    expect(page.locator("#c-correction")).to_be_hidden()

    # Missing answers are named beside each field, and focus moves to the first one.
    page.get_by_role("button", name="Check and preview").click()
    expect(page.locator("#c-part-error")).to_be_visible()
    expect(page.locator("#c-part")).to_be_focused()

    page.select_option("#c-part", "confounding")
    page.fill("#c-statement", "The study concludes that the food causes depression.")
    page.fill("#c-quote", quote)
    page.fill("#c-problem", "Physical activity may change after symptoms begin, so adjusting for it is not enough.")
    page.fill("#c-impact", "Some of the association could come from early symptoms.")
    page.select_option("#c-direction", "bigger")
    page.fill("#c-name", "Dana <b>Reyes</b>")
    page.fill("#c-email", "dana@hospital.org")
    page.fill("#c-role", "Psychiatrist")
    page.fill("#c-conflicts", "None")
    page.select_option("#c-ai_use", "none")
    page.check("#c-confirm_read")
    page.check("#c-confirm_privacy")
    page.get_by_role("button", name="Check and preview").click()
    result = page.locator("#c-result")
    expect(result).to_contain_text("We found your quote in the paper")
    expect(page.locator("#c-text")).to_contain_text("Dana <b>Reyes</b>")      # shown as text, not markup
    assert sent == []
    with page.expect_download() as got:
        page.locator("#c-letter").click()
    assert got.value.suggested_filename == f"letter-draft-{RECORD}.docx"

    # An edit withdraws the preview, so what is sent is always what was shown.
    page.fill("#c-role", "Consultant psychiatrist")
    expect(result).to_be_hidden()
    page.get_by_role("button", name="Check and preview").click()
    page.locator("#c-send").click()
    expect(page.locator("#c-result-title")).to_contain_text("Your reference is CH-")
    expect(page.locator("#c-send")).to_be_hidden()
    assert len(sent) == 1 and "Consultant psychiatrist" in sent[0][1] and sent[0][2] == "dana@hospital.org"
    assert not errors, errors


def test_apply_to_review(server, browser, monkeypatch):
    from app import monitor
    sent = []
    monkeypatch.setattr(monitor, "RESEND_API_KEY", "test-key")
    monkeypatch.setattr(monitor, "ALERT_EMAIL", "owner@example.org")
    monkeypatch.setattr(monitor, "deliver", lambda to, subject, text, reply_to="": sent.append(text) or True)
    page = new_page(browser, viewport={"width": 390, "height": 844})
    expect = sync_api.expect
    page.goto(f"{server}/#/challenge")
    page.locator("#view-challenge .record-head").get_by_role("link", name="Apply to review").click()
    page.fill("#a-name", "Dana Reyes")
    page.fill("#a-email", "dana@gmail.com")
    page.fill("#a-role", "Nephrologist")
    page.fill("#a-institution", "City Hospital")
    page.get_by_label("Clinical medicine").check()
    page.select_option("#a-capacity", "1")
    page.fill("#a-conflicts", "None")
    page.check("#a-confirm")
    page.get_by_role("button", name="Send application").click()
    expect(page.locator("#a-orcid-error")).to_contain_text("so we can check who you are")
    page.fill("#a-orcid", "0000-0002-1825-0097")
    page.get_by_role("button", name="Send application").click()
    expect(page.locator("#a-result")).to_contain_text("Your reference is RV-")
    assert len(sent) == 1 and "City Hospital" in sent[0]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")   # no sideways scrolling on a phone
