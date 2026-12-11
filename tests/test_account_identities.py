"""Sign-in goes through ``account_identities`` (server-ui sign-in.md, PR 1).

Nothing a person sees changes: a GitHub sign-in reaches the same account it
always did. What changes is where that is decided: a ``github`` row in
``account_identities``, so a later provider is one more row. These pin the
ways that could go wrong: a second sign-in making a second account, an
account from before the table losing its way in, the backfill writing rows
for erased accounts or writing twice, and an erased account's GitHub id
reaching its tombstone.
"""

from __future__ import annotations

from datetime import datetime

import pytest

pytest.importorskip("fastapi")

from sqlalchemy import select  # noqa: E402

from brnrd import account_deletion, migrations  # noqa: E402
from brnrd.models import Account, AccountIdentity  # noqa: E402
from brnrd.oauth import GitHubIdentity  # noqa: E402
from brnrd.routers.accounts import account_for_github_identity  # noqa: E402
from _helpers import brnrd_client  # noqa: E402


@pytest.fixture()
def app():
    return brnrd_client().app


def _identities(db) -> list[tuple[str, str, str]]:
    rows = db.execute(select(AccountIdentity)).scalars().all()
    return sorted((r.account_id, r.provider, r.subject) for r in rows)


def test_a_first_sign_in_makes_the_account_and_its_github_identity(app):
    with app.state.SessionLocal() as db:
        account = account_for_github_identity(db, GitHubIdentity(github_id="583231", login="octocat"))

        assert account.github_id == "583231"
        assert account.github_login == "octocat"
        assert _identities(db) == [(account.id, "github", "583231")]


def test_a_second_sign_in_reaches_the_same_account_and_follows_a_rename(app):
    with app.state.SessionLocal() as db:
        first = account_for_github_identity(db, GitHubIdentity(github_id="583231", login="octocat"))
        again = account_for_github_identity(db, GitHubIdentity(github_id="583231", login="octo-renamed"))

        assert again.id == first.id
        assert again.github_login == "octo-renamed"
        assert db.query(Account).count() == 1
        assert _identities(db) == [(first.id, "github", "583231")]


def test_an_account_from_before_the_table_is_found_and_gets_its_row(app):
    # What a revision before this one left: an account row and no identity.
    with app.state.SessionLocal() as db:
        db.add(Account(id="acc_legacy", github_id="1001", github_login="old"))
        db.commit()

        account = account_for_github_identity(db, GitHubIdentity(github_id="1001", login="old"))

        assert account.id == "acc_legacy"
        assert db.query(Account).count() == 1
        assert _identities(db) == [("acc_legacy", "github", "1001")]


def test_an_account_needs_no_github_id_any_more(app):
    with app.state.SessionLocal() as db:
        db.add(Account(id="acc_nogithub_1"))
        db.add(Account(id="acc_nogithub_2"))
        db.commit()

        rows = db.execute(select(Account.github_id, Account.github_login)).all()
        assert rows == [(None, None), (None, None)]


def test_the_backfill_writes_one_row_per_live_github_account_and_is_idempotent(app):
    with app.state.SessionLocal() as db:
        db.add_all(
            [
                Account(id="acc_a", github_id="11", github_login="a"),
                Account(id="acc_b", github_id="22", github_login="b"),
                Account(id="acc_gone", github_id="deleted-0123", github_login="", deleted_at=datetime(2026, 1, 1)),
                Account(id="acc_none"),
            ]
        )
        db.add(AccountIdentity(account_id="acc_b", provider="github", subject="22"))
        db.commit()

        migrations.backfill_github_identities(db.connection())
        migrations.backfill_github_identities(db.connection())
        db.commit()

        assert _identities(db) == [("acc_a", "github", "11"), ("acc_b", "github", "22")]


def test_an_erased_accounts_github_id_signs_up_fresh(app):
    settings = app.state.settings
    with app.state.SessionLocal() as db:
        first = account_for_github_identity(db, GitHubIdentity(github_id="583231", login="octocat"))
        account_deletion.delete_account(db, settings, first)

        assert _identities(db) == []
        fresh = account_for_github_identity(db, GitHubIdentity(github_id="583231", login="octocat"))

        assert fresh.id != first.id
        assert fresh.deleted_at is None
        assert _identities(db) == [(fresh.id, "github", "583231")]
