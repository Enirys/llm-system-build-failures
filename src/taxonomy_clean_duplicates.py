import pandas as pd
import re
import unicodedata

# -------- helper to canonicalize text for deduplication --------
def canon(s):
    if pd.isna(s):
        return s
    s = str(s)
    # Unicode normalize (e.g., curly quotes)
    s = unicodedata.normalize("NFKC", s)
    # remove zero-width chars
    s = re.sub(r'[\u200B-\u200D\uFEFF]', '', s)
    # normalize all dash types to a plain hyphen
    s = re.sub(r'[\u2010\u2011\u2012\u2013\u2014\u2015]+', '-', s)
    # collapse internal whitespace and trim ends
    s = re.sub(r'\s+', ' ', s).strip()
    return s

# -------- load, dedupe on canonical keys, keep original text of first --------
df = pd.read_csv("../llm-build-failures-taxonomy.csv")  # use dtype=str if you have mixed types in columns

# build canonical keys used only for duplicate detection
df["_OC_key"] = df["OpenCoding"].apply(canon)
df["_EV_key"] = df["Evidence"].apply(canon)

before = len(df)

# drop exact/near duplicates on the pair (OpenCoding, Evidence) via keys
df_clean = df.drop_duplicates(subset=["_OC_key", "_EV_key"], keep="first").copy()

# remove helper columns
df_clean.drop(columns=["_OC_key", "_EV_key"], inplace=True)

after = len(df_clean)
print(f"Rows before: {before} | after: {after} | removed: {before - after}")

# save
df_clean.to_csv("../taxonomy_cleaned.csv", index=False)
print("Saved as cleaned_file.csv")
