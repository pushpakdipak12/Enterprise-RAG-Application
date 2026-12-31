"""Fictional regulated entities shared by the documents (penalty press releases)
and the Postgres seed data. All names are invented for testing."""

TENANTS = [
    dict(tenant_id=1, code="TRNG", legal_name="Tarangini Bank Ltd", entity_type="SCB", city="Pune", state="Maharashtra", nbfc_layer=None),
    dict(tenant_id=2, code="VDKS", legal_name="Vedaksha Small Finance Bank Ltd", entity_type="SFB", city="Kolhapur", state="Maharashtra", nbfc_layer=None),
    dict(tenant_id=3, code="ARND", legal_name="Arunodaya Sahakari Bank Ltd", entity_type="UCB", city="Sangli", state="Maharashtra", nbfc_layer=None),
    dict(tenant_id=4, code="PGST", legal_name="Pragatisetu Finserv Ltd", entity_type="NBFC", city="Bengaluru", state="Karnataka", nbfc_layer="ML"),
    dict(tenant_id=5, code="KSTJ", legal_name="Kshitij Credit Ltd", entity_type="NBFC", city="Satara", state="Maharashtra", nbfc_layer="BL"),
    dict(tenant_id=6, code="NLPL", legal_name="Nilgiri Paylite Payments Bank Ltd", entity_type="PB", city="Coimbatore", state="Tamil Nadu", nbfc_layer=None),
]
