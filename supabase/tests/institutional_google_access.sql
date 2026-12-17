-- Run only during initial migration, before the owner switches to Google.
begin;
do $$
declare test_id uuid:=gen_random_uuid(); owner_id uuid;
begin
select id into strict owner_id from public.profiles where email='gabriel.barros@ifms.edu.br';
perform set_config('request.jwt.claims',json_build_object('sub',owner_id,'amr',json_build_array(json_build_object('method','password')))::text,true);
if not public.is_admin() or public.confirm_google_login() then raise exception 'legacy failed'; end if;
begin
 insert into auth.users(id,email) values(test_id,'unlisted@ifms.edu.br');
 raise exception 'unexpected signup';
exception when others then if sqlerrm <> 'institutional_authorization_required' then raise; end if; end;
insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data,raw_app_meta_data)
values(test_id,'test-'||test_id||'@ifms.edu.br',now(),'{"full_name":"Test"}','{"labmonitor_role":"monitor"}');
perform set_config('request.jwt.claims',json_build_object('sub',test_id,'amr',json_build_array(json_build_object('method','password')))::text,true);
if public.is_active_user() then raise exception 'password bypass'; end if;
insert into auth.identities(user_id,provider_id,provider,identity_data) values(test_id,test_id::text,'google',jsonb_build_object('email','test-'||test_id||'@ifms.edu.br','email_verified',true));
perform set_config('request.jwt.claims',json_build_object('sub',test_id,'amr',json_build_array(json_build_object('method','oauth')))::text,true);
if not public.confirm_google_login() or public.is_admin() then raise exception 'oauth failed'; end if;
delete from auth.users where id=test_id;
if public.is_active_user() or exists(select from public.profiles where id=test_id) then raise exception 'orphan'; end if;
end $$;
rollback;
