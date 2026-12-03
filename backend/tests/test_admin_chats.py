import pytest
from sqlalchemy import select

from app.db import Conversation, DB, Message, User


def test_admin_can_browse_another_accounts_saved_chats(admin_client):
    with DB() as db:
        owner = User(name="Former operator", username="operator", email="operator@example.test", active=False)
        db.add(owner)
        db.flush()
        chat = Conversation(user_id=owner.id, title="Shift handover")
        db.add(chat)
        db.flush()
        db.add_all([Message(conversation_id=chat.id, role="user", content="My question"),
                    Message(conversation_id=chat.id, role="assistant", content="Saved answer")])
        db.commit()
        owner_id, chat_id = owner.id, chat.id

    root = "/api/admin/chats/users"
    me = admin_client.get("/api/auth/me").json()["user"]["id"]
    directory = {row["id"]: row for row in admin_client.get(root).json()}
    assert directory[owner_id]["chat_count"] == 1 and directory[me]["chat_count"] == 0
    path = f"{root}/{owner_id}/conversations"
    assert [row["id"] for row in admin_client.get(path).json()["conversations"]] == [chat_id]
    transcript = admin_client.get(f"{path}/{chat_id}").json()
    assert transcript["owner"] == "Former operator" and transcript["title"] == "Shift handover"
    assert [(m["role"], m["content"]) for m in transcript["messages"]] == [
        ("user", "My question"), ("assistant", "Saved answer")]
    assert admin_client.get(f"{root}/{me}/conversations/{chat_id}").status_code == 404
    assert admin_client.get(f"{root}/missing/conversations").status_code == 404
    assert admin_client.get("/api/conversations").json() == []
    assert admin_client.get(f"/api/conversations/{chat_id}").status_code == 404
    assert admin_client.delete(f"/api/conversations/{chat_id}").status_code == 404


@pytest.mark.parametrize("role", ["user", "editor"])
def test_chat_browser_requires_an_admin_session(admin_client, role):
    paths = ["/api/admin/chats/users", "/api/admin/chats/users/u/conversations",
             "/api/admin/chats/users/u/conversations/c"]
    with DB() as db:
        db.scalar(select(User)).role = role
        db.commit()
    for path in paths:
        assert admin_client.get(path).status_code == 403
    admin_client.cookies.clear()
    for path in paths:
        assert admin_client.get(path).status_code == 401
