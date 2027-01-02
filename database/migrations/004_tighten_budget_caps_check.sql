-- =============================================================================
-- Migration 004: Siết chặt ràng buộc budget_caps.amount > 0
-- Mục tiêu: Đồng bộ DB hiện tại với 001_init_schema.sql (AUD-17)
-- =============================================================================

ALTER TABLE budget_caps
    DROP CONSTRAINT IF EXISTS budget_caps_amount_check;

ALTER TABLE budget_caps
    ADD CONSTRAINT budget_caps_amount_check CHECK (amount > 0);

COMMENT ON COLUMN budget_caps.amount IS 'Số tiền chi tiêu tối đa cho phép trong danh mục (VND, luôn > 0)';
