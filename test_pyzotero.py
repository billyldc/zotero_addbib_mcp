from pyzotero import Zotero
import os

library_id = os.environ["ZOTERO_USER_ID"]  # replace with your library ID
library_type = 'user'  # or 'group' if you're accessing a group library
api_key = os.environ["ZOTERO_API_KEY"]  # replace with your API key

zot = Zotero(library_id, library_type, api_key)  # local=True for read access to local Zotero
items = zot.top(limit=5)
# we've retrieved the latest five top-level items in our library
# we can print each item's item type and ID
for item in items:
    print(f"Item: {item['data']['itemType']} | Key: {item['data']['key']}")