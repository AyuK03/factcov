INC-88 was a SEV-1 incident that affected checkout-api on 29 November 2026. checkout-api depends on session-cache, which reads jwt_ttl.

PR 412 shortened jwt_ttl from 3600s to 60s, and nobody had reviewed it. PR 412 caused INC-88.

PR 415 resolved INC-88 by raising jwt_ttl to 10 minutes. ADR-009 governs jwt_ttl, which must stay at or above 900s. INC-88 is still open.
