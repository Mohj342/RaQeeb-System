| Action | شرطي المرور<br/>Traffic officer | ضابط الأمن<br/>Security officer | المدير<br/>Manager | المدير الأعلى<br/>Super-admin |
|---|---|---|---|---|
| View violations in own geographic zone | Allowed | Denied (1) | Allowed (all zones in region) | Allowed |
| View region-wide reports / statistics | Denied | Denied | Allowed (own region) | Allowed |
| View blacklist | Denied (explicit) | Allowed | Allowed (read-only, region oversight) | Allowed |
| Add to blacklist | Denied (explicit) | Allowed | Denied (1) | Allowed |
| Receive blacklist-hit alerts (incl. suspected matches) | Denied | Allowed | Denied (1) | Allowed |
| View live tracking | Denied | Allowed | Denied (1) | Allowed |
| View severity-weight configuration | Denied | Denied | Allowed | Allowed |
| Adjust severity-weight configuration (new version) | Denied | Denied | Allowed | Allowed |
| Adjust confidence thresholds (plate / incident-internal / incident-medical) | Denied | Denied | Denied (1) | Allowed |
| Manage users (create / deactivate / assign zone) | Denied | Denied | Denied | Allowed |
| Access audit log | Denied | Denied | Denied | Allowed |
| Receive incident alerts (own camera zone) (2) | Allowed | Allowed | Allowed | Allowed |
| Acknowledge incident alerts (logged) | Allowed | Allowed | Allowed | Allowed |
| Open incident clip link (no approval gate; access logged) | Allowed | Allowed | Allowed | Allowed |
| Add / manage responder entities (data-only operation) | Denied | Denied | Denied | Allowed |
| Serve on 3-person plate-review panel (at own tier) | Allowed | Allowed | Allowed (incl. escalated cases) | Allowed (final tier) |
| Filter/search detections by vehicle type (plate color) within own visibility scope | Allowed | Allowed | Allowed | Allowed |

(1) Least-privilege default: not explicitly granted in the role description, so denied by default; adjustable per deployment policy by super-admin without changing the 4-tier model.
(2) Deliberate exception to role-scoping: incident alerts reach everyone in the camera's zone regardless of role, since it's a public-safety matter. Every action above writes to the audit log.
