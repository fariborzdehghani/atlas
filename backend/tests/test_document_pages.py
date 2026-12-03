from sqlalchemy import select

from app.db import DB, Document, KnowledgeBase, User


def test_library_pages_search_folders_and_access(admin_client):
    with DB() as db:
        kb = KnowledgeBase(name="Paged")
        hidden = KnowledgeBase(name="Restricted", groups=["restricted"])
        db.add_all([kb, hidden])
        db.flush()
        ident, hidden_id = kb.id, hidden.id
        db.add_all([Document(kb_id=ident, title=f"Manual {i:03}", filename="a.txt",
                             path="", status="ready", equipment=["P-5010"])
                    for i in range(105)])
        db.add(Document(kb_id=ident, title="Nested manual", filename="b.txt",
                        path="", folder_path="pumps/manuals"))
        db.commit()
    url = f"/api/knowledge/{ident}/documents"
    first = admin_client.get(url).json()
    second = admin_client.get(url, params={"offset": 50}).json()
    assert first["total"] == 105 and len(first["items"]) == 50
    assert not {d["id"] for d in first["items"]} & {d["id"] for d in second["items"]}
    assert len(admin_client.get(url, params={"offset": 100}).json()["items"]) == 5
    assert admin_client.get(url, params={"limit": 101}).status_code == 422
    assert admin_client.get(url, params={"offset": -1}).status_code == 422
    assert admin_client.get(url, params={"search": "P-5010"}).json()["total"] == 105
    assert admin_client.get(url, params={"search": "%"}).json()["total"] == 0
    assert admin_client.get(url, params={"folder": "pumps"}).json()["total"] == 0
    assert admin_client.get(url, params={"folder": "pumps", "search": "Nested"}).json()["total"] == 1
    with DB() as db:
        user = db.scalar(select(User))
        user.role = "user"
        db.commit()
    assert admin_client.get(f"/api/knowledge/{hidden_id}/documents").status_code == 404
