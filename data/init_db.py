import sqlite3
import sys
from pathlib import Path

DB_PATH = Path(__file__).parent / "lectures.db"

LECTURES = [
    # (titre, titre_alternatif, auteur, type, genre, note, statut)
    ("Le Meurtre de Roger Ackroyd", "The Murder of Roger Ackroyd", "Agatha Christie", "livre", "polar", 5.0, "lu"),
    ("Ils étaient dix", "And Then There Were None", "Agatha Christie", "livre", "polar", 5.0, "lu"),
    ("Avant d'aller dormir", "Before I Go to Sleep", "S. J. Watson", "livre", "thriller", 4.0, "lu"),
    ("La Vérité sur l'affaire Harry Quebert", "The Truth About the Harry Quebert Affair", "Joël Dicker", "livre", "polar", None, "en_cours"),
    ("Nymphéas noirs", "Black Water Lilies", "Michel Bussi", "livre", "polar", 4.0, "lu"),
    ("Soul Eater", None, "Atsushi Ohkubo", "manga", "shonen", 3.0, "lu"),
    ("Tokyo Revengers", None, "Ken Wakui", "manga", "shonen", 2.5, "lu"),
    ("Shingeki no Kyojin", "Attack on Titan", "Hajime Isayama", "manga", "dark fantasy", 4.0, "lu"),
    ("Death Note", None, "Tsugumi Ohba / Takeshi Obata", "manga", "thriller", 5.0, "lu"),
    ("Fullmetal Alchemist", "Hagane no Renkinjutsushi", "Hiromu Arakawa", "manga", "aventure", 5.0, "lu"),
    ("Bakuman", None, "Tsugumi Ohba / Takeshi Obata", "manga", "tranche de vie", 4.0, "lu"),
    ("JoJo's Bizarre Adventure", "JoJo no Kimyou na Bouken", "Hirohiko Araki", "manga", "aventure", 3.5, "lu"),
]


def main():
    if DB_PATH.exists() and "--reinit" not in sys.argv:
        print("La base existe déjà : rien n'a été modifié.")
        print("Pour la recréer (ce qui efface tes ajouts et tes notes), lance : python data/init_db.py --reinit")
        return
    DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE lectures (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            titre            TEXT NOT NULL,
            titre_alternatif TEXT,
            auteur           TEXT NOT NULL,
            type             TEXT NOT NULL CHECK (type IN ('livre', 'manga')),
            genre            TEXT NOT NULL,
            note             REAL CHECK (note IS NULL OR (note >= 0 AND note <= 5)),
            statut           TEXT NOT NULL CHECK (statut IN ('lu', 'en_cours', 'a_lire'))
        )
        """
    )
    conn.executemany(
        "INSERT INTO lectures (titre, titre_alternatif, auteur, type, genre, note, statut) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        LECTURES,
    )
    conn.commit()
    conn.close()
    print(f"Base créée : {len(LECTURES)} lectures")


if __name__ == "__main__":
    main()
