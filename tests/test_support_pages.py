"""Public facts must be generated; exercise the guard used by CI on real pages."""

from pathlib import Path
import pytest
from brr import support_matrix, support_pages

ROOT = Path(__file__).resolve().parents[1]


def test_public_support_facts():
    assert support_pages.check(ROOT) == []


@pytest.mark.parametrize(
    "fact",
    [
        "brnrd supports {name}.",
        "Available shells: {name}.",
        "brnrd works with {name}.",
        "{name} is supported.",
        "Supported {name}.",
        "brnrd runs {name}.",
    ],
)
def test_new_registry_member_is_also_owned(monkeypatch, fact):
    monkeypatch.setattr(
        support_matrix,
        "shell_catalog",
        lambda: [{"slug": "future", "label": "Future Shell", "cores": []}],
    )
    assert support_pages.handwritten(fact.format(name="Future Shell"))


def test_checked_blocks_cannot_bless_handwritten_text(tmp_path):
    (tmp_path / "README.md").write_text(
        "<!-- support:shells -->\nbrnrd supports an invented shell.\n<!-- /support -->"
    )
    assert any("stale generated" in e for e in support_pages.check(tmp_path))


def test_new_page_is_scanned_and_install_commands_are_owned(tmp_path):
    page = tmp_path / "docs/src/content/docs/new/page.mdx"
    page.parent.mkdir(parents=True)
    page.write_text("Try `npm install -g brnrd`.")
    assert any(
        "new/page.mdx" in e and "hand-written" in e
        for e in support_pages.check(tmp_path)
    )


def test_contextual_mention_is_not_a_catalog():
    assert not support_pages.handwritten(
        "Reply in Telegram when the resident asks a question."
    )


def test_new_provider_and_new_shell_render_without_a_page_edit(monkeypatch):
    from brr import runner_cores

    monkeypatch.setattr(
        support_matrix,
        "_bundled_runner_profiles",
        lambda: {
            "claude-new-provider": {
                "shell": "claude",
                "model": "new-provider-core",
                "provider": "new-provider",
            }
        },
    )
    monkeypatch.setattr(
        runner_cores,
        "all_cores",
        lambda: {
            "future-core": {
                "shell": "future",
                "model": "future-model",
                "provider": "future-vendor",
            }
        },
    )
    catalog = support_matrix.public_catalog()
    assert {row["slug"] for row in catalog["shells"]} == {"claude", "future"}
    assert "new-provider-core" in support_pages.render("cores")
    assert "new-provider" in support_pages.render("cores")
    assert "future-model" in support_pages.render("cores")
    assert "future" in support_pages.render("shells")


def test_new_install_route_is_owned_without_a_guard_edit(monkeypatch):
    monkeypatch.setitem(
        support_matrix.INSTALL_ROUTES,
        "future",
        {"label": "Future package manager", "command": "brew install brnrd"},
    )
    assert support_pages.handwritten("Run `brew install brnrd`.")


@pytest.mark.parametrize(
    "suffix, text",
    [
        (".svelte", "<p>brnrd supports Claude Code.</p>"),
        (".ts", "export const copy = 'brnrd supports Claude Code.';"),
        (
            ".ts",
            "// header comment\nexport const copy = 'brnrd supports Claude Code.';",
        ),
        (".svelte", '<script>const copy = "brnrd supports Claude Code.";</script>'),
    ],
)
def test_guard_reaches_frontend_copy(suffix, text):
    assert support_pages.page_facts(Path("new" + suffix), text)


def test_a_literal_roster_is_a_copy_even_without_a_support_sentence(monkeypatch):
    monkeypatch.setattr(
        support_matrix,
        "shell_catalog",
        lambda: [
            {"slug": "future", "label": "Future Shell", "cores": []},
            {"slug": "other", "label": "Other Shell", "cores": []},
        ],
    )
    assert support_pages.code_facts("""
        const choices = [
            {slug: 'future', label: 'Future Shell'},
            {slug: 'other', label: 'Other Shell'},
        ];
    """)


def test_quotes_in_js_comments_and_regexes_do_not_hide_following_copy():
    assert support_pages.code_facts("""
        // don't treat this apostrophe as a string
        const quote = /["']/;
        const copy = 'brnrd supports Claude Code.';
    """)


def test_guard_owns_a_handwritten_provider_claim():
    assert support_pages.handwritten("brnrd supports opencode-go.")


def test_a_new_provider_and_changed_defaults_need_no_page_edit(monkeypatch):
    from brr.loom.runtime import providers

    entry = providers.Provider(
        "future-api",
        "future-model",
        "https://example.test/api",
        "https://example.test/usage",
        17,
    )
    monkeypatch.setitem(providers.PROVIDERS, entry.name, entry)
    row = next(
        p
        for p in support_matrix.public_catalog()["providers"]
        if p["body"] == entry.name
    )
    assert row["harness"] == "claude"
    assert row["model"] == entry.model
    table = support_pages.render("providers")
    assert all(value in table for value in (entry.name, entry.model))
    assert row["budgetUsd"] == 17
    assert row["usageUrl"] == entry.usage_url
    assert support_pages.handwritten("brnrd supports future-api.")


def test_a_handwritten_provider_table_is_owned():
    assert support_pages.handwritten(
        "| Body | Default model |\n| --- | --- |\n| `opencode-go` | `made-up` |"
    )


def test_generic_service_suppliers_are_not_runtime_provider_support_claims():
    assert not support_pages.handwritten(
        "The service relies on providers: our host, our payment processor, GitHub for sign-in and forge access."
    )


def test_hero_membership_uses_connector_metadata_not_detail_text(monkeypatch):
    from copy import deepcopy

    groups = deepcopy(support_matrix.REACH_GROUPS)
    monkeypatch.setattr(support_matrix, "REACH_GROUPS", groups)
    slack = next(s for g in groups for s in g["surfaces"] if s["id"] == "slack-app")
    slack["detail"] = "This wording can change independently."
    assert "Slack" not in support_pages.render("reach-line")
    slack["loomConnector"] = True
    assert "Slack" in support_pages.render("reach-line")
    assert "Slack" in support_pages.render("readme-diagram")


def test_concrete_reach_copy_and_whole_diagrams_are_generated():
    hero = support_pages.render("reach-line")
    assert hero.startswith("**Reach it from ")
    assert "configured door" not in hero and "hosted identities" not in hero
    labels = support_matrix.reach_labels()
    assert all(label in hero for label in labels)
    for group in support_matrix.REACH_GROUPS:
        for surface in group["surfaces"]:
            label = support_matrix.door(surface["platformSlug"]).label
            if not surface["loomConnector"] and label not in labels:
                assert label not in hero
    for name in ("readme-diagram", "docs-diagram"):
        text = support_pages.render(name)
        assert text.startswith("```text\n") and text.endswith("\n```")
        assert all(
            row["slug"].capitalize() in text for row in support_matrix.shell_catalog()
        )
    intro = support_pages.render("docs-intro")
    assert intro.startswith("Send a task from ")
    assert all(label in intro for label in support_matrix.self_hosted_labels())


def test_a_handwritten_copy_of_a_generated_diagram_is_rejected():
    assert support_pages.handwritten(support_pages.render("readme-diagram"))
    assert support_pages.handwritten(support_pages.render("docs-diagram"))


def test_inline_fragment_is_checked_and_does_not_hide_changed_text(tmp_path):
    text = "Use " + support_pages.inline("command/main") + " then continue."
    assert support_pages.refresh(text) == text
    assert not support_pages.handwritten(text)
    changed = text.replace("curl -fsSL", "curl --wrong")
    assert support_pages.refresh(changed) != changed


def test_whole_install_fence_keeps_the_next_step():
    text = support_pages.render("fence/1")
    assert (
        text
        == "```bash\n"
        + support_matrix.INSTALL_ROUTES["main"]["command"]
        + "\nbrnrd setup\n```"
    )


def test_every_door_explains_its_carriage():
    assert all(d.carrier for d in support_matrix.DOORS)
    assert "managed cloud gate" in support_matrix.door("whatsapp").carrier


def test_docs_landing_roster_is_a_sentence_and_uses_carrier_metadata(monkeypatch):
    from dataclasses import replace

    assert support_pages.render("shells").startswith("brnrd runs ")
    assert support_pages.render("shells").endswith(" on your machine.")
    assert (
        "WhatsApp (through brnrd.dev's managed cloud gate)"
        in support_pages.inline_render("self-hosted-live-list")
    )
    monkeypatch.setattr(
        support_matrix,
        "DOORS",
        tuple(
            replace(d, live_note="future carrier") if d.slug == "whatsapp" else d
            for d in support_matrix.DOORS
        ),
    )
    assert "WhatsApp (future carrier)" in support_pages.inline_render(
        "self-hosted-live-list"
    )
