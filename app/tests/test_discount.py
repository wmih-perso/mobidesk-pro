"""Remise répartie en dinars entiers (app/discount.py)."""

from app.discount import allocate_remise


def _total(lines, prices):
    return sum(qty * p for (qty, _old), p in zip(lines, prices))


def test_vente_khaled_total_exact_sans_centimes():
    # Vente réelle du 08/12 : 4500 + 1730 + 800 + 700, remise 30 DA.
    lines = [(1, 450000), (1, 173000), (1, 80000), (1, 70000)]
    prices, applied = allocate_remise(lines, 3000)
    assert applied == 3000
    assert all(p % 100 == 0 for p in prices)
    assert _total(lines, prices) == 773000 - 3000
    assert prices == [448300, 172300, 79700, 69700]


def test_remise_avec_quantites():
    lines = [(1, 175000), (2, 80000)]  # 3350 DA, remise 50
    prices, applied = allocate_remise(lines, 5000)
    assert applied == 5000
    assert all(p % 100 == 0 for p in prices)
    assert _total(lines, prices) == 335000 - 5000


def test_sans_remise_prix_inchanges():
    lines = [(1, 175000), (3, 5000)]
    assert allocate_remise(lines, 0) == ([175000, 5000], 0)


def test_remise_non_repartissable_est_reduite():
    # 5 DA sur une seule ligne de 10 pièces : impossible en DA entiers par pièce.
    prices, applied = allocate_remise([(10, 5000)], 500)
    assert prices == [5000] and applied == 0
    # 25 DA sur 10 pièces : 2 DA par pièce = 20 DA appliqués.
    prices, applied = allocate_remise([(10, 5000)], 2500)
    assert prices == [4800] and applied == 2000


def test_remise_plafonnee_au_total():
    lines = [(1, 10000), (2, 5000)]
    prices, applied = allocate_remise(lines, 999999)
    assert applied == 20000
    assert prices == [0, 0]
