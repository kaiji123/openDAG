"""Browser regression test for Quantum Nodes, against a fixed six-paper fixture.

The fixture is a frozen copy of the six approved records that mention Physical activity, so the
counts below do not move when the live dataset grows. Skipped when Playwright is not installed.

Run: pytest -q -m browser   (one-time setup: pip install playwright && playwright install chromium)
"""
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
            b = p.chromium.launch()
        except sync_api.Error:   # no bundled Chromium: fall back to an installed Chrome
            b = p.chromium.launch(channel="chrome")
        yield b
        b.close()


def test_quantum_node_record_to_network_and_back(server, browser):
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    expect = sync_api.expect
    record = db.get_record(RECORD)
    node = next(n for n in record["dag"]["nodes"] if n["label"] == VARIABLE)

    page.goto(f"{server}/#/record/{RECORD}")
    dags = page.locator("#cmp-body table").first.locator("tbody tr")
    expect(dags).to_have_count(1)
    expect(page.locator("#impact-body")).not_to_contain_text("Loading")
    page.locator("#cmp-propose").click()
    form = page.locator(".alt-form")
    form.locator(f'[data-role="{node["id"]}"]').select_option("mediator")
    form.locator(f'[data-adj="{node["id"]}"]').uncheck()
    form.locator(".check-alt").click()
    expect(form.locator(".alt-msg")).to_have_text("The alternative fits the paper's diagram and has no cycles.")
    form.locator("[type=submit]").click()
    expect(form.locator(".alt-msg")).to_contain_text("20 to 1,500")   # rationale and name are required
    form.locator("textarea[name=rationale]").fill("Activity may be changed by diet, so it could mediate rather than confound.")
    form.locator("input[name=name]").fill("Browser Test")
    form.locator("[type=submit]").click()

    expect(dags).to_have_count(2)
    expect(dags.nth(1)).to_contain_text("proposed · unreviewed")
    page.locator('#cmp-body [data-dag="1"]').click()
    expect(page.locator("#cmp-detail")).to_contain_text(f"{VARIABLE}: confounder → mediator")
    expect(page.locator("#cmp-dag canvas").first).to_be_visible()
    adjustment = page.locator(".adj-table")
    expect(adjustment.locator("thead th")).to_have_count(3)

    # The proposal shows beside the variable in Network › Compare, and the record itself is unchanged.
    page.goto(f"{server}/#/network")
    page.locator("#net-detail .qn-pick", has_text=VARIABLE).click()
    page.locator("#qn-compare").click()
    expect(page.locator("#screen-body .metric")).to_have_count(5)
    expect(page.locator("#model-body")).to_contain_text("Role when used as a covariate")
    expect(page.locator("#alts-body .alt-item")).to_contain_text("Browser Test")
    assert next(n for n in db.get_record(RECORD)["dag"]["nodes"] if n["id"] == node["id"])["role"] == node["role"]
    assert not errors, errors


def test_reviewer_splits_a_wrong_merge(server, browser):
    from app import config, db
    config.ADMIN_TOKEN, saved = "test-token", config.ADMIN_TOKEN
    try:
        page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
    page = browser.new_page(viewport={"width": 1300, "height": 900})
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
