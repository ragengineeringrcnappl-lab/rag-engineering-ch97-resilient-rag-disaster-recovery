"""One module per agent. Each agent owns one responsibility and one failure contract.

identity_agent       verifies the bearer token and reads the principal's roles
retrieval_agent      ACL-filtered pgvector search behind the vector_store policy
generation_agent     answer generation behind the model policy
verification_agent   citation validity, authorisation and groundedness checks
fallback_agent       chooses cached procedure, retrieval-only or abstention
audit_agent          writes the AnswerTrace and the append-only audit event (and approved cache)
ingestion_agent      fetches documents through the source_connector policy; drains the durable queue
index_agent          chunks, embeds and writes an immutable candidate snapshot through the index policy
promotion_agent      runs retrieval tests and the validator; promotes or rejects; rolls back
recovery_agent       backup, verified restore and post-restore reconciliation
chaos_agent          chaos experiments: inject, observe, recover, and record reproducible evidence
"""
