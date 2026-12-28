// The invented records behind the sample report: an online shop whose customers get a limited time
// to pay. They use the D1 schema with everyday names, so that anyone can follow the example.
//
// Outage 7 has no CAUSED_BY edge: the records only make update 12 a possible cause. Outage 8 names
// its cause.

CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE;

CREATE FULLTEXT INDEX entity_text IF NOT EXISTS FOR (n:Entity) ON EACH [n.name, n.title, n.summary, n.key];

CREATE
  (:Entity:Service {id: 'payment-page', name: 'payment page', summary: 'Where customers pay'}),
  (:Entity:Service {id: 'search-page', name: 'search page', summary: 'Where customers search'}),
  (:Entity:Config {id: 'time-to-pay', key: 'time to pay', value: '15 minutes', prev_value: '1 minute', updated_at: '2026-11-27T20:00:00Z'}),
  (:Entity:Config {id: 'search-time', key: 'search time', value: '1 second', prev_value: '10 seconds', updated_at: '2026-12-02T09:00:00Z'}),
  (:Entity:PR {id: 'update-12', number: 12, title: 'Shorter time to pay', author: 'Maya', merged_at: '2026-11-27T17:00:00Z'}),
  (:Entity:PR {id: 'update-15', number: 15, title: 'More time to pay', author: 'Leo', merged_at: '2026-11-27T20:00:00Z'}),
  (:Entity:PR {id: 'update-20', number: 20, title: 'Faster search', author: 'Maya', merged_at: '2026-12-02T09:00:00Z'}),
  (:Entity:Incident {id: 'outage-7', summary: 'Payments failed', occurred_at: '2026-11-27T18:00:00Z', status: 'resolved'}),
  (:Entity:Incident {id: 'outage-8', summary: 'Search found nothing', occurred_at: '2026-12-02T11:00:00Z', status: 'open'}),
  (:Entity:ADR {id: 'rule-3', title: 'Enough time to pay', status: 'accepted', rule_text: 'Time to pay must stay >= 10 minutes', decided_at: '2026-08-14'});

UNWIND [
  ['update-12', 'time-to-pay', '10 minutes -> 1 minute'],
  ['update-15', 'time-to-pay', '1 minute -> 15 minutes'],
  ['update-20', 'search-time', '10 seconds -> 1 second']
] AS row
MATCH (a:Entity {id: row[0]}), (b:Entity {id: row[1]})
CREATE (a)-[:MODIFIED {diff: row[2]}]->(b);

UNWIND [['payment-page', 'time-to-pay'], ['search-page', 'search-time']] AS row
MATCH (a:Entity {id: row[0]}), (b:Entity {id: row[1]})
CREATE (a)-[:READS]->(b);

UNWIND [['outage-7', 'payment-page'], ['outage-8', 'search-page']] AS row
MATCH (a:Entity {id: row[0]}), (b:Entity {id: row[1]})
CREATE (a)-[:AFFECTED]->(b);

MATCH (a:Entity {id: 'outage-8'}), (b:Entity {id: 'update-20'})
CREATE (a)-[:CAUSED_BY]->(b);

MATCH (a:Entity {id: 'outage-7'}), (b:Entity {id: 'update-15'})
CREATE (a)-[:RESOLVED_BY]->(b);

MATCH (a:Entity {id: 'rule-3'}), (b:Entity {id: 'time-to-pay'})
CREATE (a)-[:GOVERNS]->(b);
