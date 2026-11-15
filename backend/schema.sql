-- xlang lens: MariaDB schema (MariaDB Cloud serverless; laptop 12.3 for development)

-- Paragraphs, content-addressed: hash = sha1(lang|text)[:16]. Immutable, so no system versioning.
-- emb: bge-m3 (1024 float32), HNSW index for "the same claim elsewhere" across all cached articles and languages.
CREATE TABLE IF NOT EXISTS xl_para (
  hash     CHAR(16) PRIMARY KEY,
  lang     VARCHAR(12) NOT NULL,
  text     TEXT NOT NULL,
  nums     JSON,
  refs     JSON,
  emb      VECTOR(1024) NOT NULL,
  VECTOR INDEX (emb) M=16 DISTANCE=cosine
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- The revision of each edition we last read. History of revisions seen via FOR SYSTEM_TIME.
CREATE TABLE IF NOT EXISTS xl_page (
  qid        VARCHAR(16) NOT NULL,
  lang       VARCHAR(12) NOT NULL,
  title      VARCHAR(255) NOT NULL,
  rev_id     BIGINT NOT NULL,
  notes      JSON,
  PRIMARY KEY (qid, lang)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 WITH SYSTEM VERSIONING;

-- Which paragraphs each edition had. A new revision replaces the rows; history keeps the old ones.
CREATE TABLE IF NOT EXISTS xl_page_para (
  qid      VARCHAR(16) NOT NULL,
  lang     VARCHAR(12) NOT NULL,
  pos      SMALLINT NOT NULL,
  section  VARCHAR(255) NOT NULL DEFAULT '',
  hash     CHAR(16) NOT NULL,
  PRIMARY KEY (qid, lang, pos),
  KEY (hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 WITH SYSTEM VERSIONING;

-- LLM result per cluster of matched paragraphs; key = sha1(sorted member hashes | prompt version | model).
CREATE TABLE IF NOT EXISTS xl_verdict (
  cluster_key  CHAR(40) PRIMARY KEY,
  model        VARCHAR(64) NOT NULL,
  result       JSON,
  in_tok       INT, out_tok INT, ms INT,
  created      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Discrepancies currently shown for an article (per pivot edition). A finding that disappears after an edit is
-- deleted; FOR SYSTEM_TIME ALL then tells when it was first seen and when it was resolved.
CREATE TABLE IF NOT EXISTS xl_finding (
  id          CHAR(16) NOT NULL,
  qid         VARCHAR(16) NOT NULL,
  pivot       VARCHAR(12) NOT NULL,
  kind        ENUM('fact','framing') NOT NULL,
  langs       VARCHAR(64) NOT NULL,
  what        VARCHAR(500) NOT NULL,
  payload     JSON,
  cluster_key CHAR(40) NOT NULL,
  PRIMARY KEY (id),
  KEY (qid, pivot)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 WITH SYSTEM VERSIONING;

CREATE TABLE IF NOT EXISTS xl_source_check (
  finding_id  CHAR(16) PRIMARY KEY,
  result      JSON,
  created     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS xl_sitelinks (
  qid      VARCHAR(16) PRIMARY KEY,
  links    JSON NOT NULL,
  fetched  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Where each paragraph sits on the atlas map (viz/), and its nearest paragraphs in other languages.
-- how='umap': laid out by viz/export.py; how='knn': placed later by the gateway from a vector search over xl_para.
CREATE TABLE IF NOT EXISTS xl_para_map (
  hash    CHAR(16) PRIMARY KEY,
  x       FLOAT NOT NULL,
  y       FLOAT NOT NULL,
  nn      JSON,
  how     ENUM('umap','knn') NOT NULL,
  placed  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- "Same claim elsewhere" results; reused while xl_para has not grown (n_para)
CREATE TABLE IF NOT EXISTS xl_similar (
  k        CHAR(40) PRIMARY KEY,
  n_para   INT NOT NULL,
  hits     JSON,
  created  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Which theme an article belongs to (atlas filter and theme × edition-pair grid). Filled by themes.py from the
-- article sets in prewarm.py; an article has at most one theme.
CREATE TABLE IF NOT EXISTS xl_theme (
  qid    VARCHAR(16) PRIMARY KEY,
  theme  VARCHAR(32) NOT NULL,
  added  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  KEY (theme)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
