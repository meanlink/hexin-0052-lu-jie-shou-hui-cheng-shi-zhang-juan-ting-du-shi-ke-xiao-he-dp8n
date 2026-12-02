-- 050_witness_retrace.sql
-- 见证撤回与补走重排：旧站序停用保留，补走以新批次(phase)写入。

-- 1) guide_stops 改为按“站序批次(phase)”组织：phase=1 为开卡初排，
--    撤回重排后写入 phase=2.. 的补走站序；active=false 表示旧站序已停用。
ALTER TABLE guide_stops ADD COLUMN IF NOT EXISTS phase smallint NOT NULL DEFAULT 1;
ALTER TABLE guide_stops ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true;
ALTER TABLE guide_stops ADD COLUMN IF NOT EXISTS leg text NOT NULL DEFAULT 'forward'
    CHECK (leg IN ('forward','retrace'));

-- 先解除见证表对旧主键 (card_id,mark) 的外键，再重建 guide_stops 约束。
ALTER TABLE dwell_witnesses DROP CONSTRAINT IF EXISTS dwell_witnesses_card_id_mark_fkey;

ALTER TABLE guide_stops DROP CONSTRAINT IF EXISTS guide_stops_pkey;
ALTER TABLE guide_stops DROP CONSTRAINT IF EXISTS guide_stops_card_id_ordinal_key;
ALTER TABLE guide_stops ADD CONSTRAINT guide_stops_pkey PRIMARY KEY (card_id, phase, mark);
ALTER TABLE guide_stops
    ADD CONSTRAINT guide_stops_card_phase_ordinal_key UNIQUE (card_id, phase, ordinal);

-- 2) dwell_witnesses 按批次版本化，并保留撤回痕迹（原见证可对账）。
ALTER TABLE dwell_witnesses ADD COLUMN IF NOT EXISTS phase smallint NOT NULL DEFAULT 1;
ALTER TABLE dwell_witnesses ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'active'
    CHECK (status IN ('active','withdrawn'));
ALTER TABLE dwell_witnesses ADD COLUMN IF NOT EXISTS withdrawn_at timestamptz;
ALTER TABLE dwell_witnesses ADD COLUMN IF NOT EXISTS withdrawn_by bigint REFERENCES users(id);

ALTER TABLE dwell_witnesses DROP CONSTRAINT IF EXISTS dwell_witnesses_pkey;
ALTER TABLE dwell_witnesses ADD CONSTRAINT dwell_witnesses_pkey PRIMARY KEY (card_id, phase, mark);
ALTER TABLE dwell_witnesses
    ADD CONSTRAINT dwell_witnesses_card_phase_mark_fkey
    FOREIGN KEY (card_id, phase, mark) REFERENCES guide_stops(card_id, phase, mark);
CREATE INDEX IF NOT EXISTS idx_dwell_witnesses_card_status
    ON dwell_witnesses(card_id, status);

-- 3) 撤回记录：每条被主管撤回的见证一行，串起原见证与补走批次。
CREATE TABLE IF NOT EXISTS witness_withdrawals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    card_id bigint NOT NULL REFERENCES guide_cards(id),
    phase smallint NOT NULL,
    mark text NOT NULL,
    actor bigint NOT NULL REFERENCES users(id),
    reason text,
    origin_mark text,
    retrace_id bigint,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_witness_withdrawals_card
    ON witness_withdrawals(card_id, id);

-- 4) 补走重排批次：扣时以 charge_ms 记账，重试按批次幂等，不重复扣时。
CREATE TABLE IF NOT EXISTS guide_retraces (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    card_id bigint NOT NULL REFERENCES guide_cards(id),
    withdrawal_id bigint REFERENCES witness_withdrawals(id),
    phase smallint NOT NULL,
    missed_mark text NOT NULL,
    origin_mark text,
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued','ready','held','failed')),
    route_ms integer CHECK (route_ms IS NULL OR route_ms >= 0),
    charge_ms integer NOT NULL DEFAULT 0 CHECK (charge_ms >= 0),
    walked_ms integer,
    remaining_ms integer,
    route_spec jsonb,
    job_id bigint REFERENCES jobs(id),
    attempt integer NOT NULL DEFAULT 0,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE (card_id, phase)
);
CREATE INDEX IF NOT EXISTS idx_guide_retraces_card ON guide_retraces(card_id, id);

ALTER TABLE witness_withdrawals
    ADD CONSTRAINT witness_withdrawals_retrace_fkey
    FOREIGN KEY (retrace_id) REFERENCES guide_retraces(id);

-- 5) 卡片状态扩展：replanning=重排进行中，held=余时不足暂扣；
--    active_phase 指向当前生效站序批次；walked_ms/supplement_ms 为共用窗口台账。
ALTER TABLE guide_cards DROP CONSTRAINT IF EXISTS guide_cards_state_check;
ALTER TABLE guide_cards ADD CONSTRAINT guide_cards_state_check
    CHECK (state IN ('queued','blocked','ready','witnessed','replanning','held'));
ALTER TABLE guide_cards ADD COLUMN IF NOT EXISTS active_phase smallint NOT NULL DEFAULT 1;
ALTER TABLE guide_cards ADD COLUMN IF NOT EXISTS walked_ms integer;
ALTER TABLE guide_cards ADD COLUMN IF NOT EXISTS supplement_ms integer NOT NULL DEFAULT 0;
