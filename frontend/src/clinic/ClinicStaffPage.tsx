import { useState, type FormEvent } from 'react';
import { api } from '../api';
import { useAuth } from '../auth';
import Badge from '../components/Badge';
import { Card, ErrorBox, Field, PageHeading, SuccessBox, inputCls, primaryBtn, secondaryBtn } from '../components/ui';
import { ROLE_LABEL, fmtAgo } from '../format';
import type { ClinicStaff, NewClinicStaff } from '../types';
import { useLoad } from '../useLoad';

/** Clinic portal: the clinic manages sign-ins for its own staff (REQ-012), without calling the system administrator. */

const EMPTY: NewClinicStaff = { username: '', fullName: '', password: '', role: 'CLINICIAN' };

function AddStaffForm({ facilityName, onAdded }: { facilityName: string; onAdded: (s: ClinicStaff) => void }) {
  const [u, setU] = useState<NewClinicStaff>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof NewClinicStaff>(k: K, v: NewClinicStaff[K]) => setU((x) => ({ ...x, [k]: v }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!u.fullName.trim() || !u.username.trim()) return setError('Enter the full name and a username.');
    if (u.password.length < 8) return setError('Passwords must be at least 8 characters.');
    setBusy(true);
    setError(null);
    try {
      const created = await api.addClinicStaff({ ...u, fullName: u.fullName.trim() });
      setU({ ...EMPTY, role: u.role });
      onAdded(created);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
      <Field label="Full name" htmlFor="sfull">
        <input id="sfull" value={u.fullName} onChange={(e) => set('fullName', e.target.value)} placeholder="e.g. Sr N. Sithole" className={inputCls} maxLength={150} />
      </Field>
      <Field label="Username" htmlFor="sname">
        <input id="sname" value={u.username} onChange={(e) => set('username', e.target.value.replace(/\s/g, '').toLowerCase())} placeholder="e.g. n.sithole" className={inputCls} autoComplete="off" maxLength={60} />
      </Field>
      <Field label="Account type" htmlFor="srole">
        <select id="srole" value={u.role} onChange={(e) => set('role', e.target.value as NewClinicStaff['role'])} className={inputCls}>
          <option value="CLINICIAN">Clinician / Nurse</option>
          <option value="CLINIC">Clinic staff (records office)</option>
        </select>
      </Field>
      <Field label="Clinic" htmlFor="sfac">
        <input id="sfac" value={facilityName} disabled className={inputCls + ' bg-canvas text-ink-faint'} />
      </Field>
      <Field label="Temporary password" htmlFor="spass" className="sm:col-span-2">
        <input id="spass" type="text" value={u.password} onChange={(e) => set('password', e.target.value)} placeholder="At least 8 characters" className={inputCls} autoComplete="new-password" maxLength={100} />
        <p className="mt-1.5 text-xs text-ink-faint">Give this to the person securely. You can reset it later.</p>
      </Field>
      {error && <div className="sm:col-span-2"><ErrorBox>{error}</ErrorBox></div>}
      <div className="sm:col-span-2"><button type="submit" disabled={busy} className={primaryBtn}>{busy ? 'Creating…' : 'Create Account'}</button></div>
    </form>
  );
}

function ResetPasswordForm({ person, onDone, onCancel }: { person: ClinicStaff; onDone: () => void; onCancel: () => void }) {
  const [pw, setPw] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (pw.length < 8) return setError('Passwords must be at least 8 characters.');
    setBusy(true);
    setError(null);
    try {
      await api.resetClinicStaffPassword(person.id, pw);
      onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="mt-3 flex w-full flex-col gap-2 rounded-lg bg-canvas p-3">
      <label htmlFor={`rp-${person.id}`} className="text-[13px] font-semibold">New temporary password for {person.fullName}</label>
      <div className="flex flex-wrap gap-2">
        <input id={`rp-${person.id}`} type="text" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="At least 8 characters" className={inputCls + ' max-w-[280px]'} autoComplete="new-password" autoFocus maxLength={100} />
        <button type="submit" disabled={busy} className={primaryBtn}>{busy ? 'Saving…' : 'Set password'}</button>
        <button type="button" onClick={onCancel} className={secondaryBtn}>Cancel</button>
      </div>
      {error && <ErrorBox>{error}</ErrorBox>}
    </form>
  );
}

export default function ClinicStaffPage() {
  const { user: me } = useAuth();
  const staff = useLoad(api.clinicStaff);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [resetting, setResetting] = useState<string | null>(null);

  const toggleActive = async (s: ClinicStaff) => {
    setActionError(null);
    setMessage(null);
    try {
      await api.setClinicStaffActive(s.id, !s.active);
      setMessage(`${s.fullName} ${s.active ? 'disabled — they have been signed out' : 'enabled'}.`);
      staff.reload();
    } catch (e) {
      setActionError((e as Error).message);
    }
  };

  return (
    <div className="mx-auto max-w-[1180px]">
      <PageHeading title="Staff" sub={`Sign-ins for ${me?.facilityName ?? 'this clinic'}. Add new staff, reset forgotten passwords and disable accounts of people who have left.`} />

      {message && <div className="mb-5"><SuccessBox>{message}</SuccessBox></div>}
      {actionError && <div className="mb-5"><ErrorBox>{actionError}</ErrorBox></div>}

      <div className="grid gap-8 lg:grid-cols-[1.4fr_1fr]">
        <Card title={`Accounts at this clinic (${staff.data?.length ?? 0})`}>
          {staff.error && <ErrorBox>{staff.error}</ErrorBox>}
          <ul className="divide-y divide-line">
            {staff.data?.map((s) => (
              <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <span className="min-w-0">
                  <span className={'block text-[15px] font-semibold ' + (s.active ? '' : 'text-ink-faint line-through')}>
                    {s.fullName} {s.signedInNow && <Badge tone="good">Signed in</Badge>}
                  </span>
                  <span className="block text-[13px] text-ink-muted">
                    <span className="font-mono">{s.username}</span> &middot; {ROLE_LABEL[s.role]} &middot; last sign-in {fmtAgo(s.lastLoginAt)}
                  </span>
                </span>
                <span className="flex gap-2">
                  <button onClick={() => { setResetting(s.id); setMessage(null); }} className={secondaryBtn + ' !px-3 !py-1.5 text-xs'}>Reset password</button>
                  {s.id !== me?.id && (
                    <button onClick={() => toggleActive(s)} className={secondaryBtn + ' !px-3 !py-1.5 text-xs'}>{s.active ? 'Disable' : 'Enable'}</button>
                  )}
                </span>
                {resetting === s.id && (
                  <ResetPasswordForm
                    person={s}
                    onCancel={() => setResetting(null)}
                    onDone={() => { setResetting(null); setMessage(`Password reset for ${s.fullName}. They have been signed out everywhere.`); }}
                  />
                )}
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Add a staff member">
          <AddStaffForm
            facilityName={me?.facilityName ?? ''}
            onAdded={(s) => { setMessage(`Account created: ${s.username} (${ROLE_LABEL[s.role]}). They can sign in with "Clinician / Nurse".`); staff.reload(); }}
          />
        </Card>
      </div>
    </div>
  );
}
