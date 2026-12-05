--- DDL：安全生产法规标准工作台
--- 注意：FTS5 虚拟表由应用层显式写入（jieba 分词结果），不依赖触发器

-- ============ 抓取源配置 ============
CREATE TABLE IF NOT EXISTS sources (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    key            TEXT UNIQUE NOT NULL,
    name           TEXT NOT NULL,
    url            TEXT NOT NULL,
    channel        TEXT NOT NULL,            -- mem_list | openstd_gb | hbba_json | html_list
    type_default   TEXT,                     -- law|rule|gb|gb_t|hb|db|notice|draft
    region         TEXT DEFAULT '国家级',
    enabled        INTEGER DEFAULT 1,
    interval_hours INTEGER DEFAULT 24,
    max_pages      INTEGER DEFAULT 3,
    extra_json     TEXT DEFAULT '{}',
    last_run_at    TEXT,
    last_status    TEXT,
    last_error     TEXT,
    fail_count     INTEGER DEFAULT 0,
    items_total    INTEGER DEFAULT 0,
    created_at     TEXT DEFAULT (datetime('now','localtime'))
);

-- ============ 文档主表 ============
CREATE TABLE IF NOT EXISTS documents (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_uid        TEXT UNIQUE NOT NULL,
    doc_type       TEXT NOT NULL,
    title          TEXT NOT NULL,
    doc_no         TEXT,
    issuer         TEXT,
    region         TEXT,
    status         TEXT DEFAULT '现行',
    standard_kind  TEXT,                     -- 强制性|推荐性
    ics            TEXT,
    pub_date       TEXT,
    effect_date    TEXT,
    expire_date    TEXT,
    supersedes     TEXT,
    source_id      INTEGER REFERENCES sources(id),
    source_key     TEXT,
    source_url     TEXT,
    snapshot_path  TEXT,
    content_hash   TEXT,
    raw_excerpt    TEXT,
    full_text      TEXT,
    fetched_at     TEXT NOT NULL,
    published_at   TEXT,
    is_favorite    INTEGER DEFAULT 0,
    is_tracked     INTEGER DEFAULT 0,
    risk_level     TEXT,
    relevance      REAL DEFAULT 0,
    themes         TEXT,
    ai_analyzed    INTEGER DEFAULT 0,
    created_at     TEXT DEFAULT (datetime('now','localtime')),
    updated_at     TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_doc_pubdate    ON documents(pub_date DESC);
CREATE INDEX IF NOT EXISTS idx_doc_type       ON documents(doc_type);
CREATE INDEX IF NOT EXISTS idx_doc_status     ON documents(status);
CREATE INDEX IF NOT EXISTS idx_doc_region     ON documents(region);
CREATE INDEX IF NOT EXISTS idx_doc_risk       ON documents(risk_level);
CREATE INDEX IF NOT EXISTS idx_doc_tracked    ON documents(is_tracked);
CREATE INDEX IF NOT EXISTS idx_doc_source     ON documents(source_key);

-- ============ 变更留痕 ============
CREATE TABLE IF NOT EXISTS doc_changes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  INTEGER NOT NULL REFERENCES documents(id),
    change_type  TEXT NOT NULL,
    field        TEXT,
    old_value    TEXT,
    new_value    TEXT,
    prev_hash    TEXT,
    new_hash     TEXT,
    detected_at  TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_change_doc ON doc_changes(document_id, detected_at DESC);

-- ============ 分析结果 ============
CREATE TABLE IF NOT EXISTS analyses (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id       INTEGER UNIQUE NOT NULL REFERENCES documents(id),
    engine            TEXT NOT NULL DEFAULT 'rule',
    ai_model          TEXT,
    summary           TEXT,
    reason            TEXT,
    reason_evidence   TEXT,
    key_points        TEXT,
    impact_industries TEXT,
    impact_roles      TEXT,
    impact_scope      TEXT,
    actions           TEXT,
    risk_level        TEXT,
    risk_basis        TEXT,
    tags              TEXT,
    confidence        REAL,
    degraded          INTEGER DEFAULT 1,
    analyzed_at       TEXT DEFAULT (datetime('now','localtime'))
);

-- ============ 合规台账 ============
CREATE TABLE IF NOT EXISTS ledger (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id      INTEGER NOT NULL REFERENCES documents(id),
    assessment       TEXT NOT NULL DEFAULT '待判定',   -- 适用|不适用|待判定
    assess_reason    TEXT,
    applicable_scope TEXT,
    requirement      TEXT,
    action_plan      TEXT,
    owner_dept       TEXT,
    owner_person     TEXT,
    due_date         TEXT,
    progress         TEXT DEFAULT '未开始',
    evidence_note    TEXT,
    closed_at        TEXT,
    created_at       TEXT DEFAULT (datetime('now','localtime')),
    updated_at       TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_ledger_status ON ledger(assessment, progress);

-- ============ 证据附件 ============
CREATE TABLE IF NOT EXISTS evidence (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ledger_id    INTEGER REFERENCES ledger(id),
    document_id  INTEGER REFERENCES documents(id),
    kind         TEXT,
    path         TEXT,
    sha256       TEXT,
    size_bytes   INTEGER,
    note         TEXT,
    created_at   TEXT DEFAULT (datetime('now','localtime'))
);

-- ============ 趋势汇总 ============
CREATE TABLE IF NOT EXISTS trends (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    period        TEXT NOT NULL,
    period_key    TEXT NOT NULL,
    theme         TEXT NOT NULL,
    doc_count     INTEGER,
    delta_pct     REAL,
    top_docs      TEXT,
    industry_dist TEXT,
    summary       TEXT,
    created_at    TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE(period, period_key, theme)
);

-- ============ 抓取运行日志 ============
CREATE TABLE IF NOT EXISTS fetch_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id     INTEGER REFERENCES sources(id),
    source_key    TEXT,
    started_at    TEXT,
    finished_at   TEXT,
    status        TEXT,
    items_found   INTEGER DEFAULT 0,
    items_new     INTEGER DEFAULT 0,
    items_updated INTEGER DEFAULT 0,
    items_filtered INTEGER DEFAULT 0,
    message       TEXT
);
CREATE INDEX IF NOT EXISTS idx_run_started ON fetch_runs(started_at DESC);

-- ============ 设置 ============
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- ============ FTS5 全文检索（应用层显式写入 seg 分词列） ============
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title,
    doc_no,
    issuer,
    seg,
    tokenize="unicode61 remove_diacritics 2"
);
