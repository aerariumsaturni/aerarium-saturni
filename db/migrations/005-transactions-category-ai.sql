-- 005 — transactions: categoria assegnata dall'AI.
-- Riferimenti: ai/categorize.py (tassonomia CATEGORIE_AI), ai/llm.py (motore condiviso).
--
-- IDEMPOTENTE: ADD COLUMN IF NOT EXISTS, nessun DROP (coerente con 001-004).
-- Rieseguibile senza errori né perdita dati.
--
-- category_ai è SEPARATA da category (tecnica, dalla banca: CARD_PAYMENT, TRANSFER,
-- FEE...): la colonna tecnica resta la verità della fonte, quella AI è un arricchimento
-- rivedibile. category_ai_at data l'arricchimento (audit: quando ha deciso l'AI).
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_ai    TEXT;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_ai_at TIMESTAMPTZ;
