#!/usr/bin/env python3
"""Transform Google Shopping feed from mamtex.cz — Mergado replacement."""

import os
import re
import sys
import xml.etree.ElementTree as ET
import yaml
import requests

G_NS = "http://base.google.com/ns/1.0"
ET.register_namespace("g", G_NS)
ET.register_namespace("", "")  # default namespace


def g(tag):
    return f"{{{G_NS}}}{tag}"


def get_text(item, tag):
    el = item.find(tag)
    return (el.text or "").strip() if el is not None else ""


def set_or_create(item, tag, value):
    el = item.find(tag)
    if el is None:
        el = ET.SubElement(item, tag)
    el.text = value


def ci_contains(text, keyword):
    return keyword.lower() in text.lower()


def ci_contains_any(text, keywords):
    tl = text.lower()
    return any(k.lower() in tl for k in keywords)



def apply_material_rules(item, link, title, product_type, rules):
    for rule in rules:
        field = rule["match"]
        operator = rule.get("operator", "contains")
        value = rule["value"]
        source = {"url": link, "title": title, "product_type": product_type}[field]

        if operator == "equals":
            matched = source.strip().lower() == rule["keyword"].strip().lower()
        elif operator == "contains_any":
            matched = ci_contains_any(source, rule["keywords"])
        else:
            matched = ci_contains(source, rule.get("keyword") or rule.get("keywords", [""])[0])

        if matched:
            set_or_create(item, g("material"), value)


def apply_keyword_rules(item, element_tag, source_text, rules):
    """Apply rules in order — last match wins (mirrors Mergado priority behavior)."""
    for rule in rules:
        keywords = rule.get("keywords") or [rule["keyword"]]
        exclude = rule.get("exclude")
        if ci_contains_any(source_text, keywords):
            if not exclude or not ci_contains(source_text, exclude):
                set_or_create(item, element_tag, rule["value"])


def indent_xml(elem, level=0):
    """Add pretty-print indentation in-place."""
    pad = "\n" + "  " * level
    if len(elem):
        elem.text = pad + "  "
        for child in elem:
            indent_xml(child, level + 1)
        child.tail = pad
        elem.tail = pad
    else:
        elem.tail = pad


def main():
    with open("rules.yaml", encoding="utf-8") as f:
        rules = yaml.safe_load(f)

    feed_url = rules["feed_url"]
    print(f"Stahování feedu: {feed_url}")

    try:
        resp = requests.get(feed_url, timeout=120)
        resp.raise_for_status()
    except requests.RequestException as e:
        sys.exit(f"Chyba stahování feedu: {e}")

    print(f"Staženo: {len(resp.content) / 1024:.0f} KB")

    # Zachovat namespace deklarace z původního feedu
    raw = resp.content
    # Detekovat namespace prefix g: z feedu a zaregistrovat
    ns_matches = re.findall(rb'xmlns:(\w+)="([^"]+)"', raw[:2000])
    for prefix, uri in ns_matches:
        ET.register_namespace(prefix.decode(), uri.decode())

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        sys.exit(f"Chyba parsování XML: {e}")

    channel = root.find("channel")
    if channel is None:
        sys.exit("XML neobsahuje element <channel>")

    items = channel.findall("item")
    print(f"Nalezeno produktů: {len(items)}")

    to_remove = []

    for item in items:
        title        = get_text(item, "title")
        link         = get_text(item, "link")
        description  = get_text(item, "description")
        availability = get_text(item, g("availability"))
        category     = get_text(item, g("google_product_category")).strip()
        product_type = get_text(item, g("product_type"))

        # ── Hiding: out of stock ─────────────────────────────────────────────
        if "out of stock" in availability.lower():
            to_remove.append(item)
            continue

        # ── Pravidlo 0: g:description ← description ─────────────────────────
        if description:
            set_or_create(item, g("description"), description)

        # ── Metráž: unit pricing ─────────────────────────────────────────────
        is_metraz = (
            "505372" not in category
            and not ci_contains(link, "panel")
            and not ci_contains(link, "stylefix")
        )
        if is_metraz:
            bm = rules.get("unit_pricing_base_measure", "")
            um = rules.get("unit_pricing_measure", "")
            if bm:
                set_or_create(item, g("unit_pricing_base_measure"), bm)
            if um:
                set_or_create(item, g("unit_pricing_measure"), um)

        # ── Materiály ────────────────────────────────────────────────────────
        apply_material_rules(
            item, link, title, product_type, rules.get("material_rules", [])
        )

        # ── Výrobci strojů: g:brand ──────────────────────────────────────────
        apply_keyword_rules(item, g("brand"), title, rules.get("brands", []))

        # ── Barvy: g:color ───────────────────────────────────────────────────
        apply_keyword_rules(item, g("color"), title, rules.get("colors", []))

        # ── Vzory: g:pattern ─────────────────────────────────────────────────
        apply_keyword_rules(item, g("pattern"), title, rules.get("patterns", []))

        # ── Custom label 1: kopie g:product_type pro všechny produkty ───────────
        if product_type:
            set_or_create(item, g("custom_label_1"), product_type)

        # ── Store code: všechny produkty ─────────────────────────────────────
        sc = rules.get("store_code", "")
        if sc:
            set_or_create(item, g("store_code"), sc)

    for item in to_remove:
        channel.remove(item)

    hidden = len(to_remove)
    exported = len(items) - hidden
    print(f"Skryto (out of stock): {hidden} | Exportováno: {exported}")

    os.makedirs("output", exist_ok=True)
    out_path = "output/google-nakupy.xml"

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")  # Python 3.9+
    tree.write(out_path, xml_declaration=True, encoding="unicode")

    size_kb = os.path.getsize(out_path) / 1024
    print(f"Zapsáno: {out_path} ({size_kb:.0f} KB)")


if __name__ == "__main__":
    main()
