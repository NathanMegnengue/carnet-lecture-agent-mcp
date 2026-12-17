import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "lectures.db"

LECTURES = [
    # (titre, auteur, type, genre, note, statut)
    ("Le Meurtre de Roger Ackroyd", "Agatha Christie", "livre", "polar", 5.0, "lu"),
    ("Ils étaient dix", "Agatha Christie", "livre", "polar", 5.0, "lu"),
    ("Avant d'aller dormir", "S. J. Watson", "livre", "thriller", 4.0, "lu"),
    ("La Vérité sur l'affaire Harry Quebert", "Joël Dicker", "livre", "polar", None, "en_cours"),
    ("Nymphéas noirs", "Michel Bussi", "livre", "polar", 4.0, "lu"),
    ("Soul Eater", "Atsushi Ohkubo", "manga", "shonen", 3.0, "lu"),
    ("Tokyo Revengers", "Ken Wakui", "manga", "shonen", 2.5, "lu"),
    ("Shingeki no Kyojin", "Hajime Isayama", "manga", "dark fantasy", 4.0, "lu"),
    ("Death Note", "Tsugumi Ohba / Takeshi Obata", "manga", "thriller", 5.0, "lu"),
    ("Fullmetal Alchemist", "Hiromu Arakawa", "manga", "aventure", 5.0, "lu"),
    ("Bakuman", "Tsugumi Ohba / Takeshi Obata", "manga", "tranche de vie", 4.0, "lu"),
    ("JoJo's Bizarre Adventure", "Hirohiko Araki", "manga", "aventure", 3.5, "lu"),
]


def main():
    DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE lectures (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            titre  TEXT NOT NULL,
            auteur TEXT NOT NULL,
            type   TEXT NOT NULL CHECK (type IN ('livre', 'manga')),
            genre  TEXT NOT NULL,
            note   REAL CHECK (note IS NULL OR (note >= 0 AND note <= 5)),
            statut TEXT NOT NULL CHECK (statut IN ('lu', 'en_cours', 'a_lire'))
        )
        """
    )
    conn.executemany(
        "INSERT INTO lectures (titre, auteur, type, genre, note, statut) VALUES (?, ?, ?, ?, ?, ?)",
        LECTURES,
    )
    conn.commit()
    conn.close()
    print(f"Base créée : {len(LECTURES)} lectures")


if __name__ == "__main__":
    main()
