// One tile on the Integrations overview (integrations/overview.mdx): logo, name and the kind of
// integration, linking to its guide, example or listing. The grid styles are the wr-int-* rules in style.css.
export const IntegrationTile = ({ name, href, kind, logo }) => {
  const external = href.startsWith("http");
  return (
    <a
      className="wr-int-tile"
      href={href}
      {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}
    >
      <img className="wc-icon" src={logo} alt="" width="40" height="40" loading="lazy" />
      <span className="wr-int-name">{name}</span>
      <span className="wr-int-kind">{kind}</span>
    </a>
  );
};
