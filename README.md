# Flux public des offres de la fonction publique

Cet outil génère un instantané national de métadonnées sur les offres récentes de Choisir le service public. Le flux contient la référence de l’offre, les dates de première publication et de fin de publication annoncée, un code départemental et les indicateurs structurés disponibles sur le contrat, le télétravail et le temps de travail.

Les données sont issues du jeu « Les offres diffusées sur Choisir le Service Public » produit par la Direction générale de l’administration et de la fonction publique (DGAFP) et diffusé sous Licence Ouverte 2.0. Chaque instantané identifie la ressource et sa date de mise à jour. [Jeu de données officiel](https://www.data.gouv.fr/datasets/les-offres-diffusees-sur-choisir-le-service-public) · [Licence Ouverte 2.0](https://www.etalab.gouv.fr/licence-ouverte-open-licence/).

Les valeurs sont normalisées dans un ensemble fermé. Les dates reflètent la source au moment de la collecte. Vérifiez le statut actuel de toute offre sur le [portail Choisir le service public](https://choisirleservicepublic.gouv.fr/nos-offres/).

Le workflow planifié chaque lundi peut être lancé manuellement depuis **Actions**. Il utilise un exécuteur Linux standard public, une fenêtre de cinq minutes et une publication de moins de 5 Mio. [Tarification GitHub Actions](https://docs.github.com/en/actions/concepts/billing-and-usage).
