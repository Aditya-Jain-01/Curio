function normalize(value) {
  return (value ?? "").trim().replace(/\s+/gu, " ").toLowerCase();
}

export function findBookMatches(records, title, author) {
  const titleKey = normalize(title);
  const authorKey = normalize(author);
  if (!titleKey || !authorKey) return [];

  return records.filter((record) => (
    normalize(record.title) === titleKey && normalize(record.author) === authorKey
  ));
}
