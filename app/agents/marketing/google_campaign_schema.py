"""Fields shared by Logan's draft and preflight tools."""

from copy import deepcopy

_TEXTS = {"type": "array", "items": {"type": "string"}}
LEAD_FIELDS = ["FULL_NAME", "FIRST_NAME", "LAST_NAME", "EMAIL", "PHONE_NUMBER",
               "POSTAL_CODE", "CITY", "REGION", "COUNTRY", "WORK_EMAIL",
               "COMPANY_NAME", "WORK_PHONE", "JOB_TITLE"]


def campaign_fields() -> dict:
    return deepcopy({
        "ad_groups": {"type": "array", "maxItems": 20,
            "description": "Search: one group per distinct website product/service theme, each with its own copy.",
            "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "final_url": {"type": "string"},
                "keywords": {"type": "array", "maxItems": 20, "items": {
                    "type": "object", "properties": {"text": {"type": "string"},
                    "match_type": {"type": "string", "enum": ["PHRASE", "EXACT", "BROAD"]}},
                    "required": ["text", "match_type"]}},
                "headlines": {**_TEXTS, "minItems": 3, "maxItems": 15},
                "descriptions": {**_TEXTS, "minItems": 2, "maxItems": 4}},
                "required": ["name", "keywords", "headlines", "descriptions"]}},
        "sitelinks": {"type": "array", "maxItems": 8,
            "description": "Search/PMax: real pages found on the website; never invent URLs.",
            "items": {"type": "object", "properties": {
                "text": {"type": "string", "maxLength": 25},
                "final_url": {"type": "string"},
                "description1": {"type": "string", "maxLength": 35},
                "description2": {"type": "string", "maxLength": 35}},
                "required": ["text", "final_url"]}},
        "callouts": {**_TEXTS, "maxItems": 10,
                     "description": "Search/PMax: factual benefits supported by the website, each at most 25 characters."},
        "lead_form": {"type": "object", "description": "Optional Search lead form ON Google. Ask only which supported questions and the privacy policy URL if unknown; draft the rest. Terms must be accepted by the account owner.",
            "properties": {
                "fields": {"type": "array", "items": {"type": "string", "enum": LEAD_FIELDS}},
                "privacy_policy_url": {"type": "string"},
                "headline": {"type": "string", "maxLength": 30},
                "description": {"type": "string", "maxLength": 200},
                "business_name": {"type": "string", "maxLength": 25},
                "call_to_action": {"type": "string"},
                "call_to_action_text": {"type": "string", "maxLength": 30},
                "thank_you_headline": {"type": "string", "maxLength": 30},
                "thank_you_description": {"type": "string", "maxLength": 200}},
            "required": ["fields", "privacy_policy_url", "headline", "description"]},
        "site_images": {"type": "object",
            "description": "Copy proposed_images from read_website. Optional for Search, required shapes for Display/PMax when absent from the account. The card previews crops before upload; Google verifies eligibility.",
            "properties": {slot: {"type": "object", "properties": {
                "url": {"type": "string"}, "source": {"type": "string"},
                "width": {"type": "integer"}, "height": {"type": "integer"}},
                "required": ["url"]} for slot in ("landscape", "square", "logo")}},
        "budget_currency": {"type": "string", "description": "ISO code read from the Google Ads account; never guess or convert."},
        "language": {"type": "string", "description": "Language code, e.g. en"},
        "target_cpa": {"type": "string", "description": "In account currency, only if stated by the founder."},
    })
