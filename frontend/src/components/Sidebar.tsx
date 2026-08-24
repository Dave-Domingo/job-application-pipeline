import { NavLink, useNavigate } from "react-router-dom";
import { clearToken } from "../api/client";
import styles from "./Sidebar.module.css";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: "◈" },
  { to: "/intake", label: "Intake", icon: "⊕" },
  { to: "/applications", label: "Applications", icon: "≡" },
  { to: "/tracker", label: "Tracker", icon: "⊞" },
  { to: "/profile", label: "Profile", icon: "◉" },
];

export default function Sidebar() {
  const navigate = useNavigate();

  function handleLogout() {
    clearToken();
    navigate("/login");
  }

  return (
    <aside className={styles.sidebar}>
      <div className={styles.logo}>Job Pipeline</div>
      <nav className={styles.nav}>
        {NAV_ITEMS.map(({ to, label, icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === "/"}
            className={({ isActive }) =>
              `${styles.navItem} ${isActive ? styles.active : ""}`
            }
          >
            <span className={styles.icon}>{icon}</span>
            {label}
          </NavLink>
        ))}
      </nav>
      <button className={styles.logout} onClick={handleLogout}>
        Sign out
      </button>
    </aside>
  );
}
