# Your short-term rental registration is approved

Good news! Your short-term rental registration has been **approved**.

[[strr-registration-details.md]]

[[strr-what-you-need-to-do.md]]

## Terms and conditions

Your registration must follow the [Terms and Conditions]({{ tac_url }}). If you do not follow them, we may suspend or cancel your registration.
{% if custom_content %}

Your registration also has these conditions:

{% for line in custom_content.splitlines() if line.strip() %}- {{ line.strip().lstrip("•").strip() }}
{% endfor %}{% endif %}
[[strr-questions.md]]
