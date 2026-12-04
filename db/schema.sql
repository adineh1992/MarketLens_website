-- MarketLens database tables.
-- Safe to run many times: "IF NOT EXISTS" never deletes your data.

-- 1) One row per company
CREATE TABLE IF NOT EXISTS companies (
    cik                     CHAR(10) PRIMARY KEY,      -- SEC company ID, e.g. 0000320193
    ticker                  VARCHAR(10) NOT NULL UNIQUE,
    name                    TEXT NOT NULL,
    sic                     VARCHAR(10),               -- industry code
    sic_description         TEXT,
    fiscal_year_end         CHAR(4),                   -- MMDD, e.g. 0928 = Sep 28
    state_of_incorporation  VARCHAR(10),
    exchanges               TEXT,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 2) One row per 10-K report
CREATE TABLE IF NOT EXISTS filings (
    accession_number  VARCHAR(25) PRIMARY KEY,         -- e.g. 0000320193-24-000123
    cik               CHAR(10) NOT NULL REFERENCES companies (cik),
    form              VARCHAR(10) NOT NULL,
    fiscal_year       INTEGER NOT NULL,
    report_date       DATE,
    filing_date       DATE NOT NULL,
    primary_document  TEXT,
    url               TEXT
);

CREATE INDEX IF NOT EXISTS idx_filings_cik_year ON filings (cik, fiscal_year);

-- 3) One row per financial number (annual 10-K values only)
CREATE TABLE IF NOT EXISTS financial_facts (
    id                BIGSERIAL PRIMARY KEY,
    cik               CHAR(10) NOT NULL REFERENCES companies (cik),
    taxonomy          VARCHAR(20) NOT NULL,            -- us-gaap or dei
    concept           TEXT NOT NULL,                   -- e.g. Revenues, NetIncomeLoss
    label             TEXT,
    unit              VARCHAR(30) NOT NULL,            -- USD, shares, USD/shares
    value             NUMERIC NOT NULL,
    period_start      DATE,                            -- empty for balance-sheet values
    period_end        DATE NOT NULL,
    fiscal_year       INTEGER NOT NULL,                -- year of period_end
    form              VARCHAR(10) NOT NULL,
    filed             DATE NOT NULL,
    accession_number  VARCHAR(25) NOT NULL,            -- the 10-K this value came from
    frame             VARCHAR(20),
    -- No duplicates: one value per company + concept + unit + period
    CONSTRAINT uq_financial_facts
        UNIQUE NULLS NOT DISTINCT (cik, taxonomy, concept, unit, period_start, period_end)
);

CREATE INDEX IF NOT EXISTS idx_facts_cik_concept_year
    ON financial_facts (cik, concept, fiscal_year);
