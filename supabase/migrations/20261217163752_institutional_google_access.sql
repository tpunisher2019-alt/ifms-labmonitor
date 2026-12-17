-- Only existing accounts retain password access until their first verified Google login.
alter table public.profiles add column google_only boolean not null default false;
alter table public.profiles alter column google_only set default true;

create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  if tg_op='UPDATE' then
    if lower(new.email) is distinct from lower(old.email) then
      raise exception 'institutional_email_immutable';
    end if;
    return new;
  end if;
  -- app_metadata is set by the admin API, never by the signup form.
  if new.email is null or lower(new.email) !~ '^[^@[:space:]]+@ifms[.]edu[.]br$'
     or coalesce(new.raw_app_meta_data->>'labmonitor_role','') not in ('admin','monitor') then
    raise exception 'institutional_authorization_required';
  end if;
  insert into public.profiles(id,email,full_name,role,active,google_only)
  values(new.id,lower(new.email),new.raw_user_meta_data->>'full_name',
         new.raw_app_meta_data->>'labmonitor_role',true,true);
  return new;
end $$;

create or replace function public.is_active_user() returns boolean
language sql stable security definer set search_path='' as $$
  select exists(
    select 1 from public.profiles p join auth.users u on u.id=p.id
    where p.id=auth.uid() and p.active and u.email_confirmed_at is not null
      and lower(u.email)=lower(p.email) and lower(p.email) ~ '^[^@[:space:]]+@ifms[.]edu[.]br$'
      and (
        (not p.google_only and (auth.jwt()->'amr') @> '[{"method":"password"}]'::jsonb)
        or ((auth.jwt()->'amr') @> '[{"method":"oauth"}]'::jsonb
          and exists(select 1 from auth.identities i where i.user_id=p.id
            and i.provider='google' and lower(i.identity_data->>'email')=lower(p.email)
            and i.identity_data->>'email_verified'='true'))
      )
  )
$$;

create or replace function public.is_admin() returns boolean
language sql stable security definer set search_path='' as $$
  select public.is_active_user() and exists(
    select 1 from public.profiles where id=auth.uid() and role='admin' and active)
$$;

alter policy profiles_read_self_or_admin on public.profiles
  using ((id=auth.uid() and public.is_active_user()) or public.is_admin());

create function public.confirm_google_login() returns boolean
language plpgsql security definer set search_path='' as $$
begin
  if not public.is_active_user() or not coalesce((auth.jwt()->'amr') @> '[{"method":"oauth"}]'::jsonb,false)
  then return false; end if;
  update public.profiles set google_only=true,updated_at=now() where id=auth.uid() and not google_only;
  return true;
end $$;
revoke execute on function public.confirm_google_login() from public,anon;
grant execute on function public.confirm_google_login() to authenticated;
