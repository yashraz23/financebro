// SPEC §8: B612 Mono for numbers, B612 for words. Sentences like "You owe Ana $30.00" keep their
// words in the text face and set only the amounts (any word with a digit) in the mono face.
const AMOUNT = /(\S*\d[\d.,]*\S*)/;

export function Amounts({ text }: { text: string }) {
  return (
    <>
      {text.split(AMOUNT).map((part, i) =>
        AMOUNT.test(part) ? (
          <span key={i} className="font-mono">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  );
}
