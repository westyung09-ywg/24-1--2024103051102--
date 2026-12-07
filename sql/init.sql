-- =============================================================
-- 项目一：用 Redis 开发一个聊天室网站
-- 存储组合：MySQL 8.0（权威持久层） + Redis 5.0（实时缓存与状态层）
-- 说明：本脚本可直接执行，重复执行不会破坏已有数据。
-- =============================================================

CREATE DATABASE IF NOT EXISTS chatroom
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;

USE chatroom;

-- -------------------------------------------------------------
-- 账号表：昵称唯一性的最终裁决者
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS accounts (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  nickname      VARCHAR(32)     NOT NULL COMMENT '昵称，1-32 字符',
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  last_login_at DATETIME(3)     NULL,
  status        TINYINT         NOT NULL DEFAULT 1 COMMENT '1=正常 0=禁用',
  PRIMARY KEY (id),
  UNIQUE KEY uk_accounts_nickname (nickname)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号表（权威）';

-- -------------------------------------------------------------
-- 消息表：消息归档的最终归属，幂等键唯一
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS messages (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  idem_key    CHAR(36)        NOT NULL COMMENT '幂等键（UUID），与 Redis 消息体共用同一值',
  seq         BIGINT UNSIGNED NOT NULL COMMENT '全局消息序号，由 Redis INCR 生成，可重建',
  nickname    VARCHAR(32)     NOT NULL COMMENT '冗余昵称，历史查询不做跨库 JOIN',
  content     VARCHAR(2000)   NOT NULL COMMENT '消息内容，单条不超过 500 字',
  sent_at     DATETIME(3)     NOT NULL COMMENT '发送时间',
  archived_at DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '归档时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_messages_idem (idem_key),
  UNIQUE KEY uk_messages_seq (seq),
  KEY idx_messages_nick_seq (nickname, seq),
  KEY idx_messages_sent_at (sent_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息表（权威）';

-- -------------------------------------------------------------
-- 审计表：登录 / 登出留痕
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_logs (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  nickname   VARCHAR(32)     NOT NULL,
  action     VARCHAR(16)     NOT NULL COMMENT 'login / logout',
  ip         VARCHAR(64)     NOT NULL DEFAULT '',
  created_at DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_audit_nick_time (nickname, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审计表（权威）';
