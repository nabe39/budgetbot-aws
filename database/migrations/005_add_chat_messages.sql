-- =============================================================================
-- Migration 005: Lưu trữ lịch sử hội thoại chat theo người dùng (tối đa 30 tin/tab)
-- =============================================================================

CREATE TABLE IF NOT EXISTS chat_messages (
    id BIGSERIAL PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    tab VARCHAR(20) NOT NULL CHECK (tab IN ('chat', 'transaction')),
    sender VARCHAR(10) NOT NULL CHECK (sender IN ('user', 'bot')),
    text TEXT NOT NULL DEFAULT '',
    payload_json TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_chat_messages_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_user_tab_id
    ON chat_messages(user_id, tab, id DESC);

COMMENT ON TABLE chat_messages IS 'Lịch sử hội thoại chat của người dùng theo tab (chat / transaction), tự cắt giữ tối đa 30 tin nhắn gần nhất mỗi tab';
