-- analytics_hub: the narrow TagRole that opens ONLY "Freight Market Intelligence" (2026-12-28).
-- The report shows company margin. Their existing roles are shared with other people, so reusing one would
-- open it wider than the e-mail's own reader list. Runs BEFORE the first deploy: the seeder grants a
-- report's roles once, on creation, and silently skips a role that does not exist. Idempotent.
INSERT INTO roles (name, description)
SELECT 'Freight Market Readers', 'Opens Freight Market Intelligence only: the readers of the Monday freight e-mail'
 WHERE NOT EXISTS (SELECT 1 FROM roles WHERE name = 'Freight Market Readers');

INSERT INTO user_roles (user_id, role_id)
SELECT u.id, r.id
  FROM users u CROSS JOIN roles r
 WHERE r.name = 'Freight Market Readers'
   AND split_part(lower(u.email), '@', 1) IN ('janaya', 'jvaldez')
   AND NOT EXISTS (SELECT 1 FROM user_roles x WHERE x.user_id = u.id AND x.role_id = r.id);
