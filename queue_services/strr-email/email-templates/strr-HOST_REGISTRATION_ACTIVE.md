{% set conditions = (custom_content or "").splitlines() | map("trim", " •\t") | select | list -%}
[[strr-host-approval.md]]