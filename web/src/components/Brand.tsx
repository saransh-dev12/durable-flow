/** The wordmark. The mark is the favicon, so the two cannot drift apart. */
export function Brand() {
  return (
    <span className="brand-lockup">
      <img src="/favicon.svg" alt="" width={22} height={22} />
      Durable Flow
    </span>
  );
}
