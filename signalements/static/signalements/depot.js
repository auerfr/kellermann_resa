/* Choix du lieu : la liste ne montre que les lieux de la zone cochée (et ceux « toutes zones »).
   Sans JS, la liste complète reste groupée par zone. */
(function () {
  "use strict";
  var select = document.getElementById("id_lieu_liste");
  var bloc = document.getElementById("bloc-lieu-liste");
  var label = document.getElementById("label-lieu");
  if (!select || !bloc || !label) { return; }
  var tous = Array.prototype.map.call(select.querySelectorAll("option[data-zone]"), function (o) {
    return { valeur: o.value, texte: o.textContent, zone: o.getAttribute("data-zone") };
  });
  var radios = document.querySelectorAll('input[name="zone"]');

  function zoneCochee() {
    for (var i = 0; i < radios.length; i++) { if (radios[i].checked) { return radios[i].value; } }
    return null;  // rien de coché : tous les lieux
  }

  function majLibelle() {
    var precis = select.value && select.value !== "autre" && !bloc.classList.contains("d-none");
    label.textContent = label.getAttribute(precis ? "data-precision" : "data-libre");
  }

  function filtrer() {
    var zone = zoneCochee(), garde = select.value;
    var visibles = tous.filter(function (l) { return zone === null || zone === "" || l.zone === "" || l.zone === zone; });
    select.innerHTML = "";
    select.appendChild(new Option("— Choisir —", ""));
    visibles.forEach(function (l) { select.appendChild(new Option(l.texte, l.valeur)); });
    select.appendChild(new Option("Autre (préciser ci-dessous)", "autre"));
    select.value = garde;
    if (select.value !== garde) { select.value = ""; }
    bloc.classList.toggle("d-none", visibles.length === 0);
    if (visibles.length === 0) { select.value = ""; }
    majLibelle();
  }

  Array.prototype.forEach.call(radios, function (r) { r.addEventListener("change", filtrer); });
  select.addEventListener("change", majLibelle);
  if (tous.length) { filtrer(); }
})();

/* Page publique de dépôt : photos redimensionnées dans le navigateur, envoi sans perte.
   - validation du navigateur (required, minlength, maxlength) AVANT l'envoi ;
   - photos : côté le plus long ≤ 1600 px, JPEG 0,8, orientation respectée (EXIF retiré) ;
   - envoi via fetch : en cas d'erreur, les saisies et les photos restent dans la page.
   Sans JS, le formulaire s'envoie normalement et le serveur redimensionne. */
(function () {
  "use strict";
  var form = document.getElementById("form-signalement");
  if (!form || !window.fetch || !window.FormData || !window.Promise) { return; }

  var COTE_MAX = 1600, QUALITE = 0.8;
  var max = parseInt(form.getAttribute("data-max-photos"), 10) || 0;
  var input = document.getElementById("id_photos");
  var apercus = document.getElementById("apercu-photos");
  var msgPhotos = document.getElementById("msg-photos");
  var zoneErreurs = document.getElementById("erreurs-envoi");
  var bouton = form.querySelector("button[type=submit]");
  var libelleBouton = bouton.textContent;
  var photos = [];       // { blob, url }
  var traitements = 0;   // photos en cours de préparation

  function decoder(fichier) {
    if (window.createImageBitmap) {
      return createImageBitmap(fichier, { imageOrientation: "from-image" }).catch(function () {
        return decoderImg(fichier);
      });
    }
    return decoderImg(fichier);
  }

  function decoderImg(fichier) {
    // Les navigateurs récents appliquent l'orientation EXIF aux <img> dessinées dans un canvas.
    return new Promise(function (ok, ko) {
      var url = URL.createObjectURL(fichier);
      var img = new Image();
      img.onload = function () { URL.revokeObjectURL(url); ok(img); };
      img.onerror = function () { URL.revokeObjectURL(url); ko(new Error("illisible")); };
      img.src = url;
    });
  }

  function redimensionner(fichier) {
    return decoder(fichier).then(function (source) {
      var l = source.naturalWidth || source.width, h = source.naturalHeight || source.height;
      var r = Math.min(1, COTE_MAX / Math.max(l, h));
      var canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(l * r));
      canvas.height = Math.max(1, Math.round(h * r));
      var ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
      if (source.close) { source.close(); }
      return new Promise(function (ok, ko) {
        canvas.toBlob(function (blob) { blob ? ok(blob) : ko(new Error("encodage")); }, "image/jpeg", QUALITE);
      });
    });
  }

  function majApercus() {
    apercus.innerHTML = "";
    photos.forEach(function (p, i) {
      var div = document.createElement("div");
      div.className = "sig-apercu";
      var img = document.createElement("img");
      img.src = p.url;
      img.alt = "Photo " + (i + 1);
      var suppr = document.createElement("button");
      suppr.type = "button";
      suppr.setAttribute("aria-label", "Retirer la photo " + (i + 1));
      suppr.textContent = "×";
      suppr.addEventListener("click", function () {
        URL.revokeObjectURL(p.url);
        photos.splice(photos.indexOf(p), 1);
        msgPhotos.textContent = "";
        majApercus();
      });
      div.appendChild(img);
      div.appendChild(suppr);
      apercus.appendChild(div);
    });
    input.disabled = photos.length + traitements >= max;
  }

  input.addEventListener("change", function () {
    var fichiers = Array.prototype.slice.call(input.files || []);
    input.value = "";  // les photos préparées sont envoyées à part
    msgPhotos.textContent = "";
    var place = max - photos.length - traitements;
    if (fichiers.length > place) {
      msgPhotos.textContent = max + " photos maximum : " + (fichiers.length - Math.max(place, 0)) +
        " photo(s) n'ont pas été ajoutée(s).";
      fichiers = fichiers.slice(0, Math.max(place, 0));
    }
    fichiers.forEach(function (f) {
      traitements++;
      majApercus();
      redimensionner(f).then(function (blob) {
        photos.push({ blob: blob, url: URL.createObjectURL(blob) });
      }).catch(function () {
        msgPhotos.textContent = "La photo « " + f.name + " » n'a pas pu être lue (format non pris en charge, " +
          "par exemple HEIC). Choisissez une photo JPEG ou prenez-la depuis cette page.";
      }).then(function () {
        traitements--;
        majApercus();
      });
    });
  });

  function afficherErreurs(data) {
    var lignes = (data.erreurs || []).slice();
    Array.prototype.forEach.call(form.querySelectorAll(".sig-erreur"), function (el) { el.textContent = ""; });
    Object.keys(data.champs || {}).forEach(function (champ) {
      var el = form.querySelector('.sig-erreur[data-champ="' + champ + '"]');
      if (el) { el.textContent = data.champs[champ].join(" "); }
    });
    if (data.champs && Object.keys(data.champs).length) { lignes.push("Merci de corriger les champs signalés ci-dessous."); }
    zoneErreurs.innerHTML = "";
    lignes.forEach(function (t) { var d = document.createElement("div"); d.textContent = t; zoneErreurs.appendChild(d); });
    zoneErreurs.classList.toggle("d-none", lignes.length === 0);
    if (lignes.length) { zoneErreurs.focus(); zoneErreurs.scrollIntoView({ behavior: "smooth", block: "center" }); }
  }

  function erreurReseau() {
    afficherErreurs({ erreurs: ["L'envoi a échoué (connexion interrompue ?). Vos saisies et vos photos sont conservées : réessayez."] });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (!form.checkValidity()) { form.reportValidity(); return; }
    if (traitements > 0) {
      msgPhotos.textContent = "Préparation des photos en cours… réessayez dans un instant.";
      return;
    }
    var donnees = new FormData(form);
    donnees.delete("photos");
    photos.forEach(function (p, i) { donnees.append("photos", p.blob, "photo-" + (i + 1) + ".jpg"); });
    bouton.disabled = true;
    bouton.textContent = "Envoi en cours…";
    fetch(window.location.href, {
      method: "POST", body: donnees, credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" }
    }).then(function (r) {
      return r.json().catch(function () { throw new Error("réponse"); });
    }).then(function (data) {
      if (data.ok) { window.location.href = data.redirect; return; }
      afficherErreurs(data);
      bouton.disabled = false;
      bouton.textContent = libelleBouton;
    }).catch(function () {
      erreurReseau();
      bouton.disabled = false;
      bouton.textContent = libelleBouton;
    });
  });
})();
