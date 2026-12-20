import { HeroWave } from "../components/Heroes";
import UploadForm from "../components/UploadForm";

export default function HomePage() {
  return (
    <main id="main" className="container page-main">
      <HeroWave />
      <UploadForm />
    </main>
  );
}
