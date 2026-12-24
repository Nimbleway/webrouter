// One tile on the Integrations overview (integrations/overview.mdx): logo, name and the kind of
// integration, linking to its guide, example or listing. The grid styles are the wr-int-* rules in style.css.
// `bare` drops the logo's white plate for logos that are already a filled square.
// Leave out `logo` when the owner publishes none: the tile then shows only the name and kind.
export const IntegrationTile = ({ name, href, kind, logo, bare = false }) => {
  const external = href.startsWith("http");
  const [owner, repo] = name.split("/");
  return (
    <a
      className="wr-int-tile"
      href={href}
      {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}
    >
      {logo && <img className={bare ? "wc-icon wr-int-bare" : "wc-icon"} src={logo} alt="" width="48" height="48" loading="lazy" />}
      <span className="wr-int-name">{repo ? <>{owner}/<wbr />{repo}</> : name}</span>
      <span className="wr-int-kind">{kind}</span>
      {external && <span className="sr-only"> (opens in a new tab)</span>}
    </a>
  );
};
