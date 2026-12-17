alter table public.profiles add column siape text unique check (siape ~ '^[0-9]{7,8}$');

-- One-way switch for the legacy accounts after the owner proves Google works.
create or replace function public.confirm_google_login() returns boolean
language plpgsql security definer set search_path='' as $$
begin
  if not public.is_active_user() or not coalesce((auth.jwt()->'amr') @> '[{"method":"oauth"}]'::jsonb,false)
  then return false; end if;
  update public.profiles set google_only=true,updated_at=now()
  where not google_only and (id=auth.uid() or exists(
    select 1 from public.profiles where id=auth.uid() and role='admin'
      and lower(email)='gabriel.barros@ifms.edu.br' and active));
  return true;
end $$;
