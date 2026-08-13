"""Naukri.

Requires a signed data partnership. Implement ``discover()`` against the
partner feed when we have one.

Deliberately not implemented. Naukri's terms prohibit automated access, they
block it actively, and building it would be a legal and infrastructure
liability. The adapter interface exists precisely so a licensed feed drops in
here with zero changes anywhere else: satisfy ``SourceAdapter``, add the
enum member (already present as ``JobSource.NAUKRI_PARTNER``), register it in
``ingest/registry.py``, and the pipeline treats it like any other source.
"""
