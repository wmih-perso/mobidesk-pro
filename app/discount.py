"""Répartition d'une remise globale sur les lignes d'une vente, en dinars entiers.

La remise (montant en DA) est répartie au prorata du montant de chaque ligne,
mais chaque prix unitaire ne baisse que de dinars entiers : un prix rond reste
rond, sans centimes. Le reste de l'arrondi est donné aux lignes qui ont le plus
gros reste (méthode du plus fort reste), pour que le total retombe juste.

Une ligne de quantité N ne peut absorber la remise que par multiples de N DA
(le prix est unitaire). Si aucune ligne ne peut absorber le dernier reste (par
ex. 5 DA de remise sur une seule ligne de 10 pièces), ce reste n'est pas
appliqué : `allocate_remise` renvoie les prix et la remise réellement appliquée.
"""

from __future__ import annotations

DA = 100  # centimes par dinar


def allocate_remise(lines: list[tuple[int, int]], remise_cents: int) -> tuple[list[int], int]:
    """`lines` = [(quantité, prix unitaire en centimes)].

    Renvoie (prix unitaires après remise, remise réellement appliquée en
    centimes). La remise appliquée est égale à la remise demandée (arrondie au
    dinar inférieur) sauf si les quantités ne permettent pas de la répartir.
    """
    prices = [price for _qty, price in lines]
    subtotal = sum(qty * price for qty, price in lines)
    target = min(max(remise_cents, 0), subtotal) // DA  # en DA entiers
    if target <= 0 or subtotal <= 0:
        return prices, 0

    # Remise par pièce, en DA : part idéale arrondie à l'inférieur.
    ideal = [price * target / subtotal for _qty, price in lines]  # DA par pièce
    per_unit = [int(x) for x in ideal]
    remaining = target - sum(d * qty for d, (qty, _p) in zip(per_unit, lines))

    def can_take(i: int) -> bool:
        qty, price = lines[i]
        return 0 < qty <= remaining and (per_unit[i] + 1) * DA <= price

    # 1) Plus fort reste d'abord ; 2) puis les plus petites quantités, en boucle.
    order = sorted(range(len(lines)), key=lambda i: ideal[i] - per_unit[i], reverse=True)
    for i in order:
        if can_take(i):
            per_unit[i] += 1
            remaining -= lines[i][0]
    by_qty = sorted(range(len(lines)), key=lambda i: lines[i][0])
    progress = True
    while remaining > 0 and progress:
        progress = False
        for i in by_qty:
            if can_take(i):
                per_unit[i] += 1
                remaining -= lines[i][0]
                progress = True
                if remaining <= 0:
                    break

    result = [price - d * DA for (_qty, price), d in zip(lines, per_unit)]
    applied = (target - remaining) * DA
    return result, applied
