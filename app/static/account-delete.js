/* Account deletion in the account dialog: asks for the password and the typed username, then signs out. The account's
 * saved locations, plans, favourites and sessions are deleted with it on the server. */
(() => {
  let owner=null,generation=0,busy=false;
  const details=$('account-delete-details'),form=$('account-delete-form');
  /** Reset the form when the signed-in account changes and enable it only for a signed-in user. */
  function accountChanged(user){
    const next=user?.id??null;
    if(next!==owner){++generation;busy=false;form.reset();details.open=false;}
    owner=next;$('account-delete-fields').disabled=busy||!owner;
  }
  details.addEventListener('toggle',()=>{if(!details.open)form.reset();});
  // Do not retain entered credentials after the account dialog closes.
  $('account-dialog').addEventListener('close',()=>{form.reset();details.open=false;});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!owner||!form.reportValidity())return;
    if(accountWrites){$('account-status').textContent='Wait for your current account change to finish, then try again.';return;}
    if($('account-delete-username').value!==accountUser?.username){
      $('account-status').textContent='Type your exact username to confirm deletion.';return;
    }
    busy=true;const id=++generation,user=owner;$('account-delete-fields').disabled=true;
    const payload={password:$('account-delete-password').value,confirmation:$('account-delete-username').value};
    $('account-delete-password').value='';$('account-status').textContent='Deleting your account…';
    try{
      await accountRequest('/api/account/me','DELETE',payload);
      if(id!==generation||owner!==user)return;
      accountUser=null;registering=false;renderAccount();
      // Drop any remaining completed-search snapshot that may have been saved.
      latestParkingSearch=null;
      $('account-status').textContent='Account deleted. Your saved locations, plans and sessions have been removed.';
    }catch(error){
      if(id===generation&&owner===user)$('account-status').textContent=error.message;
    }finally{
      if(id===generation&&owner===user){busy=false;$('account-delete-fields').disabled=!owner;}
    }
  });
  window.accountDeletion={accountChanged,isBusy:()=>busy};accountChanged(accountUser);
})();
