import json
from pathlib import Path
import argparse

parser=argparse.ArgumentParser()

parser.add_argument("record",type=Path)
parser.add_argument("image",type=Path)
args=parser.parse_args()


if not args.image.is_file():
    parser.error("imagenot found :{args.image}")

book=json.loads(args.record.read_text(encoding="utf-8"))
book["image"]=args.image.name


books_path=Path(__file__).with_name("books.json")
books=json.loads(books_path.read_text(encoding="utf-8")) if books_path.exists() else []

books.append(book)
books_path.write_text(json.dumps(books,indent=2),encoding="utf-8")