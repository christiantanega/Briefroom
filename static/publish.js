const dialog = document.querySelector('dialog');
const {kind, due, upload} = dialog.querySelector('form').elements;
document.querySelector('#new-post').onclick = () => dialog.showModal();
dialog.querySelector('.quiet').onclick = () => dialog.close();

function showFields() {
  due.disabled = due.parentElement.hidden = kind.value !== 'milestone';
  upload.disabled = upload.parentElement.hidden = kind.value !== 'file';
}
kind.onchange = showFields;
showFields();

upload.onchange = () => {
  const file = upload.files[0];
  upload.setCustomValidity(file && (!file.size || file.size > 8 * 1024 * 1024)
    ? 'Choose a nonempty file up to 8 MiB.' : '');
};
