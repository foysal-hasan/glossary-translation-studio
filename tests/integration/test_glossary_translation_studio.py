import asyncio
from typing import Any
from uuid import uuid4

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.jobs import MAX_ATTEMPTS, PostgresJobs
from products.glossary_translation_studio.domain.tmx import write_tmx
from tests.conftest import World
from tests.members import join
from tests.people import program_for

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/glossary-translation-studio"
SAM, KIM = "sam@example.com", "kim@example.com"


async def ok(request: Any, status: int = 200) -> Any:
    response = await request
    assert response.status_code == status, response.text
    return response.json() if response.content else None


async def sample(world: World, client: httpx.AsyncClient) -> tuple[str, str]:
    """The addresses of the sample project and its document."""
    project = await ok(client.post(f"{BASE}/projects/sample"), 201)
    await world.work()
    url = f"{BASE}/projects/{project['id']}"
    [document] = await ok(client.get(f"{url}/documents"))
    return url, f"{BASE}/documents/{document['id']}"


async def segments(client: httpx.AsyncClient, document: str, query: str = "") -> list[dict[str, Any]]:
    return await ok(client.get(f"{document}/segments{query}"))


async def act(client: httpx.AsyncClient, segment: dict[str, Any], action: str, **more: str) -> httpx.Response:
    return await client.post(f"{BASE}/segments/{segment['id']}/{action}", json={"version": segment["version"], **more})


async def write(client: httpx.AsyncClient, segment: dict[str, Any], target: str) -> httpx.Response:
    body = {"target": target, "version": segment["version"]}
    return await client.put(f"{BASE}/segments/{segment['id']}", json=body)


async def run_task(world: World, client: httpx.AsyncClient, document: str, task: str, **body: Any) -> dict[str, Any]:
    started = await ok(client.post(f"{document}/{task}", json=body), 202)
    assert started["task_status"] == "working"
    await world.work()
    return await ok(client.get(document))


async def test_fill_from_memory(world: World) -> None:
    client = await world.sign_up(SAM)
    _, document = await sample(world, client)
    after = await run_task(world, client, document, "fill")
    assert after["task_status"] == "ready"
    assert after["task_result"]["filled"] == after["segments"] - after["waiting"] >= 2
    found = {s["source"]: s for s in await segments(client, document)}
    exact = found["You can download your invoice at any time."]
    assert exact["origin"] == "memory-exact" and exact["score"] == 100 and exact["translator"] == SAM
    refund = found["Refunds arrive within 10 days."]
    assert refund["origin"] == "memory-adapted" and "10 días" in refund["target"] and refund["status"] == "draft"
    assert len(await segments(client, document, "?status=draft")) == after["task_result"]["filled"]


async def test_long_documents_are_filled_in_parts(world: World) -> None:
    client = await world.sign_up(SAM)
    project, _ = await sample(world, client)
    text = "Your account is now active.\n" * 230
    document = await ok(client.post(f"{project}/documents", json={"name": "a", "text": text}), 201)
    after = await run_task(world, client, f"{BASE}/documents/{document['id']}", "fill")
    assert after["task_result"] == {"filled": 230} and after["waiting"] == 0
    page = await segments(client, f"{BASE}/documents/{document['id']}", "?after=100&limit=100")
    assert [s["position"] for s in page] == list(range(101, 201))


async def test_a_second_person_approves_and_the_memory_learns(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    project, document = await sample(world, sam)
    segment = (await write(sam, (await segments(sam, document))[0], "Ayuda con la facturación")).json()
    assert (await act(kim, segment, "approve")).status_code == 409
    segment = (await act(kim, segment, "submit")).json()  # Submitting for somebody does not make you the translator.
    refused = await act(sam, segment, "approve")
    assert refused.status_code == 409 and "second person" in refused.json()["message"]
    assert (await act(await program_for(world, sam), segment, "approve")).status_code == 403
    segment = (await act(kim, segment, "approve")).json()
    assert segment["status"] == "approved" and segment["reviewer"] == KIM and segment["translator"] == SAM
    found = await ok(sam.get(f"{project}/memory/search", params={"q": "Billing help"}))
    assert found["matches"][0]["score"] == 100 and found["matches"][0]["target"] == "Ayuda con la facturación"
    history = await ok(sam.get(f"{BASE}/segments/{segment['id']}/history"))
    assert [(h["action"], h["actor"]) for h in history] == [("approved", KIM), ("submitted", KIM), ("edited", SAM)]
    assert (await write(sam, segment, "Otra cosa")).json()["status"] == "draft"
    kept = await ok(sam.get(f"{project}/memory/search", params={"q": "Billing help"}))
    assert kept["matches"][0]["target"] == "Ayuda con la facturación"


async def test_nobody_approves_what_they_wrote_through_a_program(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim, program = await join(world, sam, KIM), await program_for(world, sam)
    _, document = await sample(world, sam)
    segment = (await write(program, (await segments(sam, document))[0], "Ayuda")).json()
    assert (await act(program, segment, "submit")).status_code == 403
    segment = (await act(sam, segment, "submit")).json()
    assert segment["translator"] == SAM  # Whoever submits the text of a program answers for it.
    assert (await act(sam, segment, "approve")).status_code == 409
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    async with world.services.database.transaction(org) as db:  # As left by an earlier version.
        await db.execute("UPDATE glossary_translation_studio_segments SET translator = 'api key'")
    refused = await act(kim, segment, "approve")
    assert refused.status_code == 409 and "A program wrote this" in refused.json()["message"]
    segment = (await act(sam, (await write(sam, segment, "Ayuda")).json(), "submit")).json()
    assert (await act(kim, segment, "approve")).json()["status"] == "approved"


async def test_a_glossary_error_needs_a_reason(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    _, document = await sample(world, sam)
    segment = (await write(sam, (await segments(sam, document))[1], "Puede descargar su recibo.")).json()
    assert segment["issues"][0]["rule"] == "forbidden-term"
    assert [t["source"] for t in segment["terms"]] == ["invoice"]
    refused = await act(sam, segment, "submit", override="  ")
    assert refused.status_code == 422 and "recibo" in refused.json()["message"]
    segment = (await act(sam, segment, "submit", override="The client asked for this word")).json()
    assert segment["status"] == "in_review" and segment["comment"] == "The client asked for this word"
    assert (await act(kim, segment, "approve")).status_code == 422
    assert (await act(sam, (await segments(sam, document))[0], "submit")).status_code == 409
    empty = (await write(sam, segment, " ")).json()
    assert empty["status"] == "new" and empty["origin"] == ""


async def test_request_changes(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    _, document = await sample(world, sam)
    segment = (await write(sam, (await segments(sam, document))[0], "Ayuda")).json()
    segment = (await act(sam, segment, "submit")).json()
    assert (await act(kim, segment, "request-changes", comment=" ")).status_code == 422
    assert (await act(sam, segment, "request-changes", comment="No")).status_code == 409
    segment = (await act(kim, segment, "request-changes", comment="Too short")).json()
    assert segment["status"] == "changes_requested" and segment["comment"] == "Too short"
    assert (await act(sam, segment, "submit")).json()["status"] == "in_review"


async def test_two_people_editing_at_once(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    _, document = await sample(world, sam)
    [first, *_] = await segments(sam, document)
    answers = await asyncio.gather(*(write(c, first, t) for c, t in ((sam, "Uno"), (kim, "Dos"), (sam, "Tres"))))
    assert sorted(r.status_code for r in answers) == [200, 409, 409]
    won = next(r.json() for r in answers if r.status_code == 200)
    assert (await segments(sam, document))[0]["target"] == won["target"]
    segment = (await act(sam, (await write(sam, won, "Uno")).json(), "submit")).json()
    twice = await asyncio.gather(*(act(kim, segment, "approve") for _ in range(3)))
    assert sorted(r.status_code for r in twice) == [200, 409, 409]


async def test_ai_drafts_are_checked_before_they_are_stored(world: World) -> None:
    client = await world.sign_up(SAM)
    _, document = await sample(world, client)
    last = (await segments(client, document))[-1]["position"]
    answers = {
        1: "Ayuda con pagos", 2: "Descargue su recibo.", 999: "?",
        last: "Hola {nombre}, su reembolso de 40 euros está en camino.",
    }
    world.model.answers = [{"translations": [{"id": i, "target": t} for i, t in answers.items()]}, {"translations": []}]
    after = await run_task(world, client, document, "draft")
    reasons = {r["position"]: " ".join(r["reasons"]) for r in after["task_result"]["rejected"]}
    assert after["task_status"] == "ready" and after["task_result"]["drafted"] == 1
    assert "recibo" in reasons[2] and "{nombre}" in reasons[last] and "no translation" in reasons[3]
    found = await segments(client, document)
    assert found[0]["origin"] == "ai" and found[0]["status"] == "draft" and found[1]["target"] == ""
    assert '"tarjeta de crédito"' in world.model.prompts[0] and len(world.model.prompts) == 1


async def test_ai_drafts_go_on_in_parts_up_to_the_limit(world: World) -> None:
    client = await world.sign_up(SAM)
    project, _ = await sample(world, client)
    text = "\n".join(f"Sentence {'x' * i}" for i in range(1, 60))
    document = await ok(client.post(f"{project}/documents", json={"name": "a", "text": text}), 201)
    all_of_them = {"translations": [{"id": i, "target": "Frase"} for i in range(1, 60)]}
    world.model.answers = [all_of_them] * 5
    after = await run_task(world, client, f"{BASE}/documents/{document['id']}", "draft", limit=45)
    assert after["task_result"]["drafted"] == 45 and after["waiting"] == 14 and len(world.model.prompts) == 3


async def test_an_edit_during_drafting_is_kept(world: World) -> None:
    client = await world.sign_up(SAM)
    _, document = await sample(world, client)
    [first, *_] = await segments(client, document)
    await ok(client.post(f"{document}/draft", json={}), 202)
    original = world.model.structured

    async def edit_meanwhile(**call: Any) -> Any:
        assert (await write(client, first, "Escrito a mano")).status_code == 200
        return await original(**call)

    world.model.answers = [{"translations": [{"id": 1, "target": "IA"}, {"id": 2, "target": "Descargue su factura."}]}]
    world.model.structured = edit_meanwhile
    try:
        await world.work()
    finally:
        del world.model.structured
    found = await segments(client, document)
    assert found[0]["target"] == "Escrito a mano" and found[1]["target"] == "Descargue su factura."


async def test_without_ai_everything_else_works_and_says_why(world: World) -> None:
    client = await world.sign_up(SAM)
    _, document = await sample(world, client)
    after = await run_task(world, client, document, "draft")
    assert after["task_status"] == "failed" and "not switched on" in after["task_error"]
    assert after["waiting"] == after["segments"]
    world.model.answers = [Unavailable("The AI service is busy.")]
    assert "busy" in (await run_task(world, client, document, "draft"))["task_error"]
    assert (await run_task(world, client, document, "fill"))["task_error"] is None


async def test_one_task_at_a_time_and_old_jobs_change_nothing(world: World) -> None:
    client = await world.sign_up(SAM)
    project, document = await sample(world, client)
    answers = await asyncio.gather(*(client.post(f"{document}/fill", json={}) for _ in range(3)))
    assert sorted(r.status_code for r in answers) == [202, 409, 409]
    await world.work()
    before = await ok(client.get(document))
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
        old = {"document_id": before["id"], "after": 0, "actor": "x"}
        project_id = project.rsplit("/", 1)[1]
        for run in (1, 9):
            await PostgresJobs(db).add("translation_studio.fill", old | {"run": run, "minimum": 50}, org)
            await PostgresJobs(db).add("translation_studio.draft", old | {"run": run, "left": 9}, org)
            for kind in ("import", "figures"):
                payload = {"project_id": project_id, "run": run, "actor": "x"}
                await PostgresJobs(db).add(f"translation_studio.{kind}", payload, org)
    await world.work()
    assert await ok(client.get(document)) == before and world.model.prompts == []


async def test_a_task_that_keeps_failing_gives_up(world: World) -> None:
    client = await world.sign_up(SAM)
    _, document = await sample(world, client)
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await ok(client.post(f"{document}/draft", json={}), 202)
    for _ in range(MAX_ATTEMPTS):
        await world.work()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now()")
    after = await ok(client.get(document))
    assert after["task_status"] == "failed" and "app failed" in after["task_error"]


async def test_similar_text_at_once_and_similar_meaning_after_a_job(world: World) -> None:
    client = await world.sign_up(SAM)
    project, document = await sample(world, client)
    query = {"q": "Need help? Contact support, help is support."}
    typing = await ok(client.get(f"{project}/memory/search", params=query | {"meaning": "false"}))
    assert typing["meaning"] == "not_wanted" and typing["similar"] == []
    first = await ok(client.get(f"{project}/memory/search", params=query))
    assert first["meaning"] == "pending" and first["similar"] == []
    await world.work()
    then = await ok(client.get(f"{project}/memory/search", params=query))
    assert then["meaning"] == "used" and then["similar"][0]["source"] == "Contact support if you need help."
    query = {"q": "Your account is now active."}
    await client.get(f"{project}/memory/search", params=query)
    await world.work()
    both = await ok(client.get(f"{project}/memory/search", params=query))
    assert both["matches"][0]["score"] == 100
    assert not {m["id"] for m in both["matches"]} & {m["id"] for m in both["similar"]}
    segment = next(s for s in await segments(client, document) if s["source"].startswith("Refunds"))
    offered = await ok(client.get(f"{BASE}/segments/{segment['id']}/suggestions"))
    assert offered["matches"][0]["adapted"] and "10 días" in offered["matches"][0]["target"]


async def test_new_entries_can_be_found_by_meaning_and_deleted_ones_cannot(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    project, document = await sample(world, sam)
    segment = (await write(sam, (await segments(sam, document))[0], "Ayuda")).json()
    await act(kim, (await act(sam, segment, "submit")).json(), "approve")
    query = {"q": "Help! Billing, billing; help?", "min_score": 100}
    await sam.get(f"{project}/memory/search", params=query)
    await world.work()
    [found] = (await ok(sam.get(f"{project}/memory/search", params=query)))["similar"]
    assert found["source"] == "Billing help"
    await ok(sam.delete(f"{project}/memory/{found['id']}"), 204)
    assert (await ok(sam.get(f"{project}/memory/search", params=query)))["similar"] == []


async def test_meaning_needs_english(world: World) -> None:
    client = await world.sign_up(SAM)
    body = {"name": "DE", "source_lang": "de", "target_lang": "en"}
    project = f"{BASE}/projects/{(await ok(client.post(f'{BASE}/projects', json=body), 201))['id']}"
    await ok(client.post(f"{project}/tmx", json={"text": write_tmx([("Hallo Welt", "Hello world")], "de", "en")}), 202)
    await world.work()
    found = await ok(client.get(f"{project}/memory/search", params={"q": "Hallo Welt!"}))
    assert found["meaning"] == "not_english" and found["matches"][0]["target"] == "Hello world"


async def test_export_needs_approval_and_keeps_the_layout(world: World) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    project, _ = await sample(world, sam)
    body = {"name": "a.txt", "text": "Hi.\n\n  Bye. \n"}
    document = f"{BASE}/documents/{(await ok(sam.post(f'{project}/documents', json=body), 201))['id']}"
    assert (await sam.get(f"{document}/export")).status_code == 409
    draft = await ok(sam.get(f"{document}/export", params={"allow_incomplete": True}))
    assert draft == {**body, "not_approved": [1, 2]}
    for segment, target in zip(await segments(sam, document), ("Hola.", "Adiós."), strict=True):
        submitted = (await act(sam, (await write(sam, segment, target)).json(), "submit")).json()
        assert (await act(kim, submitted, "approve")).status_code == 200
    done = {"name": "a.txt", "text": "Hola.\n\n  Adiós. \n", "not_approved": []}
    assert await ok(sam.get(f"{document}/export")) == done


async def test_glossary_and_tmx(world: World) -> None:
    client = await world.sign_up(SAM)
    body = {"name": "DE", "source_lang": "en", "target_lang": "de"}
    project = f"{BASE}/projects/{(await ok(client.post(f'{BASE}/projects', json=body), 201))['id']}"
    csv = "source,target,forbidden,note\ninvoice,Rechnung,Faktura;Beleg,\ncard,Karte,,\n"
    assert await ok(client.post(f"{project}/glossary", json={"text": csv})) == {"imported": 2}
    term = {"source": " Invoice ", "target": "Rechnung", "forbidden": ["Beleg", "Quittung"]}
    await ok(client.put(f"{project}/terms", json=term))
    terms = await ok(client.get(f"{project}/terms"))
    assert len(terms) == 2 and ["Beleg", "Quittung"] in [t["forbidden"] for t in terms]
    await ok(client.delete(f"{project}/terms/{terms[0]['id']}"), 204)
    assert (await client.delete(f"{project}/terms/{terms[0]['id']}")).status_code == 404

    ready = "Your invoice is ready."
    text = write_tmx([(ready, "Alt"), (ready, "Ihre Rechnung ist fertig.")], "en", "de")
    started = await asyncio.gather(*(client.post(f"{project}/tmx", json={"text": text}) for _ in range(2)))
    assert sorted(r.status_code for r in started) == [202, 409]
    await world.work()
    after = await ok(client.get(project))
    assert after["import_status"] == "ready" and after["import_result"] == {"imported": 1, "skipped": 0}
    exported = await client.get(f"{project}/tmx")
    assert "Ihre Rechnung ist fertig." in exported.text and "attachment" in exported.headers["content-disposition"]
    for bad in ("<tmx", '<!DOCTYPE x [<!ENTITY a "b">]><tmx/>'):
        await ok(client.post(f"{project}/tmx", json={"text": bad}), 202)
        await world.work()
        assert (await ok(client.get(project)))["import_status"] == "failed"
    assert len(await ok(client.get(f"{project}/memory"))) == 1


async def test_quality_figures(world: World) -> None:
    client = await world.sign_up(SAM)
    project, document = await sample(world, client)
    assert (await ok(client.get(f"{project}/figures")))["status"] == "none"
    await run_task(world, client, document, "fill")
    answers = await asyncio.gather(*(client.post(f"{project}/figures") for _ in range(2)))
    assert sorted(r.status_code for r in answers) == [202, 409]
    await world.work()
    figures = await ok(client.get(f"{project}/figures"))
    assert figures["status"] == "ready" and figures["result"]["memory_reuse_percent"] == 100.0
    assert figures["result"]["status"]["draft"] == figures["result"]["translated"] and figures["updated_at"]


async def test_bad_input(world: World) -> None:
    client = await world.sign_up(SAM)
    project, document = await sample(world, client)
    names = {"name": "x", "source_lang": "en"}
    [segment, *_] = await segments(client, document)
    edit = f"{BASE}/segments/{segment['id']}"
    posts: list[tuple[str, dict[str, Any]]] = [
        (f"{BASE}/projects", names | {"target_lang": "EN"}), (f"{BASE}/projects", names | {"target_lang": "!"}),
        (f"{BASE}/projects", names | {"name": " ", "target_lang": "es"}), (f"{project}/tmx", {"text": ""}),
        (f"{project}/documents", {"name": "x", "text": " \n"}), (f"{project}/glossary", {"text": "a,b\n"}),
        (f"{project}/documents", {"name": "x", "text": "a\n" * 5001}), (f"{document}/fill", {"min_score": 10}),
        (f"{document}/draft", {"limit": 501}), (f"{edit}/submit", {"version": 0}),
    ]
    for url, body in posts:
        assert (await client.post(url, json=body)).status_code == 422, (url, body)
    assert (await client.put(edit, json={"target": "x" * 6001, "version": 1})).status_code == 422
    for bad in ({"source": " ", "target": "x"}, {"source": "x", "target": "y", "forbidden": ["f"] * 21}):
        assert (await client.put(f"{project}/terms", json=bad)).status_code == 422
    for query in ({"q": " "}, {"q": "x" * 2001}, {"q": "a\x00"}, {"q": "x", "min_score": 5}):
        assert (await client.get(f"{project}/memory/search", params=query)).status_code == 422, query


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com"), await world.sign_up("bob@example.com")
    project, document = await sample(world, ann)
    segment = f"{BASE}/segments/{(await segments(ann, document))[0]['id']}"
    term = (await ok(ann.get(f"{project}/terms")))[0]["id"]
    entry = (await ok(ann.get(f"{project}/memory")))[0]["id"]
    decision = {"version": 1, "comment": "x"}
    attempts = [
        *(bob.get(f"{project}{path}") for path in ("", "/terms", "/figures", "/memory", "/tmx", "/documents")),
        bob.get(f"{project}/memory/search?q=x"), bob.post(f"{project}/figures"), bob.delete(project),
        bob.put(f"{project}/terms", json={"source": "a", "target": "b"}), bob.delete(f"{project}/terms/{term}"),
        bob.post(f"{project}/glossary", json={"text": "source,target\na,b\n"}), bob.delete(f"{project}/memory/{entry}"),
        bob.post(f"{project}/tmx", json={"text": "<tmx/>"}),
        bob.post(f"{project}/documents", json={"name": "x", "text": "x"}),
        *(bob.get(f"{document}{path}") for path in ("", "/segments", "/export")), bob.delete(document),
        *(bob.post(f"{document}/{task}", json={}) for task in ("fill", "draft")),
        *(bob.get(f"{segment}/{path}") for path in ("suggestions", "history")),
        bob.put(segment, json={"target": "x", "version": 1}),
        *(bob.post(f"{segment}/{action}", json=decision) for action in ("submit", "approve", "request-changes")),
        ann.get(f"{BASE}/projects/{uuid4()}"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert await ok(bob.get(f"{BASE}/projects")) == []


TABLES = ["projects", "terms", "memory", "vectors", "documents", "segments", "history"]


@pytest.mark.parametrize("table", TABLES)
async def test_the_database_itself_separates_customers(world: World, table: str) -> None:
    client = await world.sign_up(SAM)
    project, document = await sample(world, client)
    await run_task(world, client, document, "fill")
    await client.get(f"{project}/memory/search?q=help")
    query = f"SELECT count(*) AS n FROM glossary_translation_studio_{table}"
    async with world.services.database.transaction() as db:
        assert (await (await db.execute(query)).fetchone())["n"] == 0
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    async with world.services.database.transaction(org) as db:
        assert (await (await db.execute(query)).fetchone())["n"] > 0


async def test_paging_and_plan_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    sam = await world.sign_up(SAM)
    kim = await join(world, sam, KIM)
    project, document = await sample(world, sam)
    used = len(await segments(sam, document)) + len(await ok(sam.get(f"{project}/memory")))
    plan = PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": used + 2})
    monkeypatch.setitem(PLANS, "free", plan)
    url = f"{project}/documents"
    assert (await sam.post(url, json={"name": "x", "text": "a\nb\nc"})).status_code == 402
    answers = await asyncio.gather(*(sam.post(url, json={"name": "x", "text": "a"}) for _ in range(4)))
    assert sorted(r.status_code for r in answers) == [201, 201, 402, 402]
    first = await ok(sam.get(f"{url}?limit=2"))
    rest = await ok(sam.get(f"{url}?limit=2&before={first[-1]['id']}"))
    assert len({d["id"] for d in first + rest}) == 3 and len(rest) == 1
    segment = (await act(sam, (await write(sam, (await segments(sam, document))[0], "Ayuda")).json(), "submit")).json()
    assert (await act(kim, segment, "approve")).status_code == 402
    assert (await segments(sam, document))[0]["status"] == "in_review"  # Nothing was half saved.
    await ok(sam.post(f"{project}/tmx", json={"text": write_tmx([("New", "Nuevo")], "en", "es")}), 202)
    await world.work()
    after = await ok(sam.get(project))
    assert after["import_status"] == "failed" and "Your plan keeps" in after["import_error"]
    await ok(sam.delete(f"{BASE}/documents/{first[0]['id']}"), 204)
    assert (await act(kim, segment, "approve")).status_code == 200
