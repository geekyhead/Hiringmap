"use client";

import { useEffect, useRef, useState } from "react";

import {
  DOMAIN_LABELS,
  EXPERIENCE_BANDS,
  JOB_DOMAINS,
  WORK_MODES,
  type Domain,
  type ExperienceBand,
  type FiltersMeta,
  type JobFilterState,
  type PlaceSuggestion,
  type RoleSuggestion,
  type WorkMode,
} from "@hiringmap/shared-types";
import { searchPlaces, searchRoles } from "@/lib/api";
import { cn } from "@/lib/utils";
import { workModeLabel } from "@/lib/format";

type SearchProps = {
  onPick: (place: PlaceSuggestion) => void;
  /** Free text or a chosen title. Filters the map; does not move the camera. */
  onPickRole: (title: string) => void;
  onNearMe: () => void;
  /** The role filter currently applied, so the box can show and clear it. */
  activeRole: string;
};

export function SearchBox({ onPick, onPickRole, onNearMe, activeRole }: SearchProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<PlaceSuggestion[]>([]);
  const [roles, setRoles] = useState<RoleSuggestion[]>([]);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  // Choosing a suggestion writes it into the input, which retriggers the
  // search effect and pops the list straight back open over the map. This
  // suppresses exactly that one cycle.
  const justPicked = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    // Everything happens in the timer callback: clearing results synchronously
    // in the effect body would cascade a render on every keystroke.
    if (justPicked.current) {
      justPicked.current = false;
      return;
    }
    const timer = setTimeout(() => {
      if (query.trim().length < 2) {
        setResults([]);
        setRoles([]);
        setOpen(false);
        return;
      }
      // Both at once: the user does not tell us whether "bangalore" is a place
      // and "backend" is a role, so we ask for both and let the list show it.
      Promise.all([
        searchPlaces(query, controller.signal).catch(() => []),
        searchRoles(query, controller.signal).catch(() => []),
      ])
        .then(([places, titles]) => {
          if (controller.signal.aborted) return;
          setResults(places);
          setRoles(titles);
          setOpen(true);
        })
        .catch(() => undefined);
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  useEffect(() => {
    const onClickAway = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClickAway);
    return () => document.removeEventListener("mousedown", onClickAway);
  }, []);

  const applyFreeText = () => {
    const text = query.trim();
    if (!text) return;
    justPicked.current = true;
    onPickRole(text);
    setOpen(false);
  };

  return (
    <div ref={box} className="relative w-full sm:w-96">
      <div className="flex gap-2">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onFocus={() => (results.length > 0 || roles.length > 0) && setOpen(true)}
          onKeyDown={(event) => {
            // Enter searches whatever was typed, so a title we have no
            // suggestion for still works rather than doing nothing.
            if (event.key === "Enter") applyFreeText();
            if (event.key === "Escape") setOpen(false);
          }}
          placeholder="Search a role, company or city"
          aria-label="Search roles, companies and places"
          className="border-border bg-card focus:ring-ring w-full rounded-lg border px-3 py-2 text-sm shadow-sm outline-none focus:ring-2"
        />
        <button
          type="button"
          onClick={onNearMe}
          className="border-border bg-card hover:bg-muted shrink-0 rounded-lg border px-3 py-2 text-sm shadow-sm"
          title="Use my location"
        >
          Near me
        </button>
      </div>

      {activeRole && (
        <div className="mt-1 flex items-center gap-2">
          <span className="bg-primary text-primary-foreground inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs">
            {activeRole}
            <button
              type="button"
              onClick={() => {
                onPickRole("");
                setQuery("");
              }}
              aria-label={`Clear the ${activeRole} filter`}
              className="hover:opacity-70"
            >
              ×
            </button>
          </span>
        </div>
      )}

      {open && (roles.length > 0 || results.length > 0) && (
        <div className="border-border bg-card absolute z-20 mt-1 max-h-96 w-full overflow-y-auto rounded-lg border shadow-lg">
          {roles.length > 0 && (
            <>
              <p className="text-muted-foreground px-3 pt-2 pb-1 text-xs font-medium">Roles</p>
              <ul>
                {roles.map((role) => (
                  <li key={`role-${role.title}`}>
                    <button
                      type="button"
                      onClick={() => {
                        justPicked.current = true;
                        onPickRole(role.title);
                        setQuery(role.title);
                        setOpen(false);
                      }}
                      aria-label={`${role.title}, ${role.open_jobs} jobs`}
                      className="hover:bg-muted flex w-full items-center justify-between px-3 py-2 text-left text-sm"
                    >
                      <span className="truncate">{role.title}</span>
                      <span className="text-muted-foreground ml-2 shrink-0 text-xs">
                        {role.open_jobs} {role.open_jobs === 1 ? "job" : "jobs"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}

          {results.length > 0 && (
            <>
              <p className="text-muted-foreground border-border/60 border-t px-3 pt-2 pb-1 text-xs font-medium">
                Places
              </p>
              <ul>
                {results.map((place) => (
                  <li key={`${place.kind}-${place.name}`}>
                    <button
                      type="button"
                      onClick={() => {
                        justPicked.current = true;
                        onPick(place);
                        setQuery(place.name);
                        setOpen(false);
                      }}
                      aria-label={`${place.name}, ${place.open_jobs} jobs`}
                      className="hover:bg-muted flex w-full items-center justify-between px-3 py-2 text-left text-sm"
                    >
                      <span className="truncate">{place.name}</span>
                      <span className="text-muted-foreground ml-2 shrink-0 text-xs">
                        {place.open_jobs > 0 ? `${place.open_jobs} jobs` : "—"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}

type FilterProps = {
  filters: JobFilterState;
  meta: FiltersMeta | null;
  onChange: (next: Partial<JobFilterState>) => void;
};

export function FilterBar({ filters, meta, onChange }: FilterProps) {
  const counts = new Map(meta?.domains.map((facet) => [facet.domain, facet.count]) ?? []);

  const toggleDomain = (domain: Domain) => {
    const next = filters.domain.includes(domain)
      ? filters.domain.filter((value) => value !== domain)
      : [...filters.domain, domain];
    onChange({ domain: next });
  };

  const toggleMode = (mode: WorkMode) => {
    const next = filters.workMode.includes(mode)
      ? filters.workMode.filter((value) => value !== mode)
      : [...filters.workMode, mode];
    onChange({ workMode: next });
  };

  const active =
    filters.domain.length +
    filters.workMode.length +
    (filters.experienceBand ? 1 : 0) +
    (filters.hasSalary ? 1 : 0) +
    (filters.postedWithinDays != null ? 1 : 0);

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {JOB_DOMAINS.filter((domain) => (counts.get(domain) ?? 0) > 0).map((domain) => (
        <Chip
          key={domain}
          active={filters.domain.includes(domain)}
          onClick={() => toggleDomain(domain)}
        >
          {DOMAIN_LABELS[domain]}
          <span className="text-muted-foreground ml-1 text-[10px]">{counts.get(domain)}</span>
        </Chip>
      ))}

      <span className="bg-border mx-1 hidden h-5 w-px sm:block" />

      {WORK_MODES.map((mode) => (
        <Chip key={mode} active={filters.workMode.includes(mode)} onClick={() => toggleMode(mode)}>
          {workModeLabel(mode)}
        </Chip>
      ))}

      <select
        value={filters.experienceBand ?? ""}
        onChange={(event) =>
          onChange({ experienceBand: (event.target.value || null) as ExperienceBand | null })
        }
        aria-label="Experience"
        className="border-border bg-card rounded-full border px-2.5 py-1 text-xs"
      >
        <option value="">Any experience</option>
        {EXPERIENCE_BANDS.map((band) => (
          <option key={band} value={band}>
            {band} yrs
          </option>
        ))}
      </select>

      <Chip active={filters.hasSalary} onClick={() => onChange({ hasSalary: !filters.hasSalary })}>
        Salary shown
      </Chip>

      {/* The default 30-day window hides a lot, so it has to be visible and
          reversible rather than a silent server-side rule. */}
      <Chip
        active={filters.postedWithinDays === 0}
        onClick={() =>
          onChange({ postedWithinDays: filters.postedWithinDays === 0 ? null : 0 })
        }
        title={`Default is the last ${meta?.default_posted_within_days ?? 30} days`}
      >
        {filters.postedWithinDays === 0 ? "All dates" : "Last 30 days"}
      </Chip>

      {active > 0 && (
        <button
          type="button"
          onClick={() =>
            onChange({
              domain: [],
              workMode: [],
              experienceBand: null,
              hasSalary: false,
              postedWithinDays: null,
            })
          }
          className="text-muted-foreground hover:text-foreground ml-1 text-xs underline"
        >
          Clear ({active})
        </button>
      )}
    </div>
  );
}

function Chip({
  active,
  onClick,
  children,
  title,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
  title?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-pressed={active}
      className={cn(
        "rounded-full border px-2.5 py-1 text-xs whitespace-nowrap transition-colors",
        active
          ? "bg-primary text-primary-foreground border-transparent"
          : "border-border bg-card hover:bg-muted",
      )}
    >
      {children}
    </button>
  );
}
