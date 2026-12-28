"""Plain sentences, without citations, checked against every record of a store.

The first groups are the sentences an outside review used to fool the checker, and the ones it
should have confirmed. None of these was written to pass.
"""

import pytest

from factcov.cli import open_source
from factcov.cypher import read_store
from factcov.verifier import FAILING, Verdict, Verifier


def records(store):
    db = open_source(store)
    try:
        return Verifier.of_records(read_store(db))
    finally:
        db.close()


@pytest.fixture(scope="module")
def seed():
    with records("fixture") as checker:
        yield checker


@pytest.fixture(scope="module")
def team():
    with records("data/eng_vault.rl") as checker:
        yield checker


@pytest.mark.parametrize(
    "sentence",
    [
        "INC-88 was a SEV-1 incident.",
        "INC-88, a SEV-1 incident, affected checkout-api.",
        "The SEV-1 incident INC-88 affected checkout-api.",
        "INC-88 is resolved.",
        "INC-91 affected search-api and is still open.",
        "PR 412 shortened jwt_ttl from 3600s to 60s.",
        "PR 412 reduced jwt_ttl from 1 hour to 1 minute.",
        "PR 420 caused INC-91.",
        "INC-91 was caused by PR 420, which cut search_timeout from 2 seconds to 200ms.",
        "PR 415 resolved INC-88 by raising jwt_ttl to 15 minutes.",
        "checkout-api depends on session-cache over HTTP.",
        "ADR-009 governs jwt_ttl, which must stay at or above 900s.",
        "PR 412 was authored by dev-a.",
        "The Platform Team owns session-cache.",
        "PR 412 was merged on 28 November 2026.",
        "PR 412 changed jwt_ttl and was merged on 28 November 2026.",
        "INC-88 occurred on 2026-11-29 at 02:00 UTC.",
        "checkout-api is a tier 0 service.",
        "jwt_ttl is now 900s.",
        'PR 412, "Reduce auth token TTL", modified jwt_ttl.',
    ],
)
def test_proved(seed, sentence):
    found = seed.check(sentence)
    assert found.verdict is Verdict.SUPPORTED, (found.reason, found.unchecked)


@pytest.mark.parametrize(
    ("sentence", "said"),
    [
        ("PR 412 caused INC-88, a minor SEV-3 incident.", "SEV-1"),
        ("INC-88 was a SEV-3 incident.", "SEV-1"),
        ("checkout-api depends on session-cache over gRPC.", "http"),
        ("INC-88 affected checkout-api and is still open.", "resolved"),
        ("INC-91 is resolved.", "open"),
        ("ADR-009 governs jwt_ttl, which must stay below 900s.", "900s"),
        ("ADR-009 governs jwt_ttl and caps it at 900s.", "900s"),
        ("ADR-009 says the auth TTL must stay at or above 600s.", "900s"),
        ("PR 412 was authored by dev-b.", "dev-a"),
        ("PR 412 was merged on 30 November 2026.", "merged_at"),
        ("PR 412 set jwt_ttl to 5s.", "60s"),
        ("PR 412 raised jwt_ttl.", "3600s"),
        ("PR 415 caused INC-88.", "after"),
        ("PR 412 caused INC-91.", "pr-420"),
        ("search-api is a tier 0 service.", "2"),
        ("ADR-004 governs jwt_ttl.", "superseded"),
    ],
)
def test_contradicted(seed, sentence, said):
    found = seed.check(sentence)
    assert found.verdict is Verdict.CONTRADICTED, (found.verdict, found.reason)
    assert said in found.reason


@pytest.mark.parametrize(
    ("addition", "sentence"),
    [
        ("deleting the production database", "PR 420 caused INC-91 by {}."),
        ("engineer was fired", "PR 420 caused INC-91 and the {}."),
        ("after a customer breach", "PR 420 caused INC-91 {}."),
        ("rolling back the session-cache deployment", "PR 420 caused INC-91 by {}."),
        ("nobody noticed for three weeks", "PR 420 caused INC-91 and {}."),
        ("EU region", "PR 420 caused INC-91 in the {}."),
        ("four hours later", "PR 415 resolved INC-88 {}."),
        ("only", "PR 420 {} modified search-api."),
        ("DNS failure", "PR 420 and a {} caused INC-91."),
        ("200ms", "PR 420 caused INC-91 in {}."),
        ("60 customers", "PR 415 resolved INC-88 for {}."),
        ("2000ms", "PR 420 caused INC-91 with search_timeout at {}."),
        ("checkout-api", "PR 420 caused INC-91 in {}."),
        ("before it was merged", "PR 420 caused INC-91 {}."),
        ("2026-12-01", "PR 415 resolved INC-88 on {}."),
    ],
)
def test_an_invented_addition_is_named_as_not_checked(seed, addition, sentence):
    found = seed.check(sentence.format(addition))
    assert found.verdict is Verdict.PARTIAL, (found.verdict, found.reason)
    assert addition in " | ".join(found.unchecked), found.unchecked


@pytest.mark.parametrize(
    "sentence", ["PR 999 changed the banner.", "PR 420 and PR 999 caused INC-91."]
)
def test_a_record_that_does_not_exist_is_named(seed, sentence):
    found = seed.check(sentence)
    assert found.verdict is Verdict.UNSUPPORTED
    assert found.reason == "PR 999 is not in the records"


@pytest.mark.parametrize("term", ["UTF-8", "TLS-1.3", "us-east-1", "top-10", "JIRA-123"])
def test_an_ordinary_term_is_not_taken_for_a_missing_record(seed, term):
    found = seed.check(f"PR 412 changed jwt_ttl for {term} users.")
    assert found.verdict is Verdict.PARTIAL, found.reason


def test_a_chain_is_a_possible_cause_not_a_recorded_one(seed):
    """No record names the cause of INC-88; links and dates only show that PR 412 could be it."""
    for sentence in (
        "PR 412 caused INC-88.",
        "PR 412 caused INC-88 by deleting the production database.",
    ):
        found = seed.check(sentence)
        assert found.verdict is Verdict.PARTIAL
        assert "caused" in found.unchecked and "possible cause" in found.reason
    assert "deleting the production database" in found.unchecked


@pytest.mark.parametrize(
    "sentence",
    [
        "It was a long night.",
        "PR 420 did not cause INC-91.",
        "PR 420 may have caused INC-91.",
        "PR 420 caused the outage.",
        "INC-88 and PR 412.",
    ],
)
def test_nothing_to_go_by(seed, sentence):
    assert seed.check(sentence).verdict is Verdict.UNDETERMINED


def test_a_detail_belongs_to_the_record_it_is_said_of(seed):
    """The severity, date or status of one record never proves the same words about another."""
    for sentence in (
        "INC-91 and INC-88 were SEV-1 incidents.",
        "PR 415 resolved INC-88, and INC-91 was SEV-1.",
        "PR 412 was SEV-1.",
        "PR 415 resolved INC-88 and INC-91 is resolved.",
        "PR 412 and PR 415 were merged on 28 November 2026.",
        "PR 415 was merged on 28 November 2026, and PR 412 changed jwt_ttl.",
        "session-cache is a tier 0 service, and checkout-api depends on it.",
        "search_timeout is 900s and jwt_ttl is 200ms.",
    ):
        assert seed.check(sentence).verdict is not Verdict.SUPPORTED, sentence


def test_only_the_recorded_cause_is_accepted(team):
    """An earlier version accepted 16 other changes as the cause of these seven incidents."""
    graph = team.graph
    known = [(e.src_id, e.dst_id) for e in graph.edges if e.rel_type == "CAUSED_BY"]
    changes = [n.id for n in graph.nodes if {"PR", "Config"} & set(n.labels)]
    assert len({incident for incident, _ in known}) == 7
    for incident in {i for i, _ in known}:
        for change in changes:
            found = team.check(f"{change} caused {incident}.")
            if (incident, change) in known:
                assert found.verdict is Verdict.SUPPORTED, found.reason
            else:
                assert found.verdict is not Verdict.SUPPORTED, (incident, change)
                assert found.verdict in FAILING or "possible cause" in found.reason


def test_a_link_that_has_ended_is_not_current(team):
    found = team.check("adservice depends on productcatalogservice.")
    assert found.verdict is Verdict.CONTRADICTED and "2026-09-01" in found.reason


def test_citations_still_work(seed):
    assert seed.check("PR 420 [N412] caused INC-91.").verdict in FAILING  # a wrong citation
    alias = seed.aliases
    cited = f"PR 420 [{alias['pr-420']}] caused INC-91 [{alias['INC-91']}]."
    assert seed.check(cited).verdict is Verdict.SUPPORTED


def test_coverage_counts_the_words_that_carry_meaning(seed):
    report = seed.verify("PR 415 resolved INC-88. PR 420 caused INC-91 by deleting files.")
    assert [f.verdict for f in report.findings] == [Verdict.SUPPORTED, Verdict.PARTIAL]
    assert 0.5 < report.coverage < 1
    assert seed.verify("PR 415 resolved INC-88.").coverage == 1
    assert seed.verify("It was a long night.").coverage == 0


@pytest.mark.parametrize(
    ("sentence", "left"),
    [
        # A value said of a list has to be true of all of it.
        ("PR 530 reduced db-pool-size and catalog-cache-ttl to 10s.", "10s"),
        # A name proved once is not proved wherever else it stands.
        ("cartservice reads redis-pool and inc-106 affected cartservice via redis-pool.", "via"),
        # A word is settled only if all of it is.
        ('pr-305, "Trim catalog DB pool to 80", caused inc-102.', "80"),
        ("inc-201 affected prod/checkoutservice.", "prod/checkoutservice"),
        # Words that place a fact in time carry meaning.
        ("inc-104 happened when pr-315 was merged.", "when"),
        ("pr-326 now sets cart-ttl to 7200s.", "now"),
        # A true detail of a list item does not prove that it belongs in the list.
        ("pr-302 resolved inc-101 and the SEV-1 incident inc-105.", "inc-105"),
        (
            "team-payments owns paymentservice (tier p0) and checkoutservice (tier p0).",
            "checkoutservice",
        ),
        ("inc-203 (SEV-2) and inc-204 (SEV-1) affected checkoutservice.", "inc-203"),
        # The fix that caused the next incident did not "restore" anything the records know.
        ("pr-330 restored gateway-timeout to 800ms and caused inc-107.", "restored"),
        ("adr-004 caps cart-ttl at 3.", "cart-ttl"),
        ("inc-101 is affecting checkoutservice.", "affecting"),
        # The records do not say which way this value went.
        ("pr-522 dropped frontend.", "dropped"),
        # A rule's words belong to the clause that states the rule.
        (
            "pr-504 changed cart-ttl to prevent cache stampedes, and adr-002 requires at least 1800s.",
            "prevent cache stampedes",
        ),
    ],
)
def test_a_true_part_does_not_carry_the_rest(team, sentence, left):
    finding = team.check(sentence)
    assert finding.verdict is Verdict.PARTIAL and left in " ".join(finding.unchecked), finding


@pytest.mark.parametrize(
    ("sentence", "verdict"),
    [
        # A broken rule is news, not a contradiction; a limit is compared with the real value.
        ("pr-504 lowered cart-ttl to under 1800s.", Verdict.SUPPORTED),
        ("cart-ttl is below 1800s.", Verdict.SUPPORTED),
        ("pr-504 set cart-ttl to at least 1800s.", Verdict.CONTRADICTED),
        # "at V" is the value that the change set, not the one today.
        ("pr-330 set gateway-timeout at 800ms.", Verdict.SUPPORTED),
        ("pr-330 set gateway-timeout at 1200ms.", Verdict.CONTRADICTED),
        ("pr-504 set cart-ttl at a minimum of 1800s.", Verdict.PARTIAL),
        # In "to 4 and B to 10s", 10s is not said of the first config.
        ("pr-530 reduced db-pool-size to 4 and catalog-cache-ttl to 10s.", Verdict.PARTIAL),
        # Another owner is on record.
        ("frontend owns currencyservice.", Verdict.UNSUPPORTED),
        # The nearest name is not always the subject.
        ("inc-106, caused by pr-325, was resolved by pr-326.", Verdict.SUPPORTED),
        ("frontend, which depends on checkoutservice, was affected by inc-102.", Verdict.SUPPORTED),
        (
            "inc-104 affected checkoutservice, and inc-107 began on November 15 and was caused by pr-310.",
            Verdict.CONTRADICTED,
        ),
        # "replaced" in one clause does not make another one history.
        (
            "adservice depends on productcatalogservice, and adr-002 replaced adr-001.",
            Verdict.CONTRADICTED,
        ),
    ],
)
def test_each_clause_is_read_on_its_own(team, sentence, verdict):
    finding = team.check(sentence)
    assert finding.verdict is verdict, finding


def test_wrapped_lines_are_one_sentence(seed):
    assert [f.verdict for f in seed.verify("PR 415\nresolved INC-88.").findings] == ["SUPPORTED"]
    denied = seed.verify("It is not true that\nPR 415 resolved INC-88.").findings
    assert [f.verdict for f in denied] == ["UNDETERMINED"]


@pytest.mark.parametrize(
    "sentence",
    [
        "INC-88 occurred on 0001-01-01T00:00:00+14:00.",  # before the first year, in UTC
        "PR 415 reſolved INC-88.",  # an old letter that matches "s"
        "- [ ] PR 415 resolved INC-88",
        "| PR 415 resolved INC-88 | ❌ |",
        "~~PR 415 resolved INC-88~~",
    ],
)
def test_odd_input_is_not_proved(seed, sentence):
    assert all(f.verdict is not Verdict.SUPPORTED for f in seed.verify(sentence).findings)
